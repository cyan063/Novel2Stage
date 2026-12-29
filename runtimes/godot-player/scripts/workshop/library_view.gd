extends Panel
## 全局素材库整页（设计文档 6.16.5）：分类、卡片网格、导入向导、启用开关。
## 只做展示与事件转发，网络请求由持有者（StudioView）完成；分类与卡片字段均来自服务端，
## 未知分类按字面显示，缺失字段取默认值。

signal back_requested
signal browse_requested(scope: Dictionary)
signal import_preview_requested(source_dir: String)
signal import_confirmed(payload: Dictionary)
signal enabled_toggled(library_id: String, enabled: bool)
signal plan_toggled(library_id: String, in_plan: bool)
signal batch_requested(library_ids: Array, enabled: bool)
signal remove_requested(library_id: String)
signal refresh_requested

const FxPreview = preload("res://scripts/workshop/fx_preview.gd")
const FxLibrary = preload("res://scripts/workshop/fx_library.gd")
const LoadingView = preload("res://scripts/ui/ui_workshop_loading.gd")
const KIND_META: Array = [
	{"id": "all", "label": "全部素材", "icon": "layout-grid"},
	{"id": "portrait", "label": "人物立绘", "icon": "user-round"},
	{"id": "background", "label": "场景背景", "icon": "image"},
	{"id": "cg", "label": "剧情 CG", "icon": "layers"},
	{"id": "music", "label": "背景音乐", "icon": "music"},
	{"id": "sfx", "label": "音效与环境音", "icon": "volume-2"},
	{"id": "voice", "label": "角色配音", "icon": "mic"},
	{"id": "stage_fx", "label": "舞台特效", "icon": "sparkles"},
]
const IMPORT_KINDS: Array = [
	{"id": "portrait", "label": "立绘"}, {"id": "background", "label": "背景"},
	{"id": "cg", "label": "剧情 CG"}, {"id": "music", "label": "音乐"},
	{"id": "sfx", "label": "音效与环境音"}, {"id": "voice", "label": "配音"},
]
const ASSET_NAMES := {
	"portrait": "立绘", "background": "背景", "item": "道具", "cg": "剧情 CG", "cover": "封面",
	"bgm": "音乐", "ambient": "环境音", "sfx": "音效", "voice": "录音",
}

var _libraries: Array = []
var plan_libraries: Array = []
var _has_project: bool = false
var _kind: String = "all"
var _sort := OptionButton.new()
var _source: UISegmented
var _tag_search: LineEdit
var _tags := ItemList.new()
var _tag_counts: Dictionary = {}
var _tag_aliases: Dictionary = {}
var _tag_groups: Dictionary = {}
var _tag_order: Array = []
var _shown: Array = []
var _checks: Dictionary = {}
var _pending_checks: Array = []
var _actions: Array[BaseButton] = []
var _select_all := UIButton.new("全选", "ghost")
var _invert := UIButton.new("反选", "ghost")
var _selection: Label
var _enable := UIButton.new()
var _disable := UIButton.new()
var _saving := false
var _main := HBoxContainer.new()
var _load_view := LoadingView.new("library", LoadingView.Layout.BOOKS)
var _refresh := UIButton.new("", "icon", "refresh-cw")
var _progress := LoadingView.inline_progress()
var _import_progress := LoadingView.inline_progress()
var _load_error: Label
var _scroll := ScrollContainer.new()
var _grid: GridContainer
var _back_btn: UIButton
var _side: VBoxContainer
var _status: Label
var _bg: ColorRect
var _dialog: UIModal
var _src_edit: LineEdit
var _preview_lbl: Label
var _name_edit: LineEdit
var _id_edit: LineEdit
var _license_edit: LineEdit
var _author_edit: LineEdit
var _kind_seg: UISegmented
var _unknown_chk: UIToggle
var _unclassified_chk: UIToggle
var _confirm_btn: UIButton
var _file_dialog: FileDialog
var _edits: Array[Control] = []
var _recognized: int = 0
var _unclassified: int = 0
var _licenses_complete: bool = false
var _all_items_licensed: bool = false
var _import_pending: bool = false

const SOURCE_HINT: String = "支持 ZIP 和文件夹。优先读取 library.json，再按 ch/、bg/、cg/、bgm/、sfx/、amb/、voice/ 识别。"


func _init() -> void:
	set_process(false)
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	add_to_group(UITheme.GROUP)
	_build()
	visibility_changed.connect(func() -> void:
		set_process(is_visible_in_tree() and _grid.get_child_count() < _shown.size())
	)


func _build() -> void:
	_bg = ColorRect.new()
	_bg.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_bg.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(_bg)
	var root: VBoxContainer = VBoxContainer.new()
	root.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	root.offset_left = 20; root.offset_top = 14; root.offset_right = -20; root.offset_bottom = -14
	root.add_theme_constant_override("separation", UITheme.space(3))
	add_child(root)

	var head: HFlowContainer = HFlowContainer.new()
	head.add_theme_constant_override("h_separation", UITheme.space(3))
	head.add_theme_constant_override("v_separation", UITheme.space(2))
	root.add_child(head)
	_back_btn = UIButton.new("大厅", "ghost", "home")
	_back_btn.pressed.connect(func() -> void: back_requested.emit())
	head.add_child(_back_btn)
	head.add_child(UITheme.label("素材库", "text_primary", "font_size_title", true, "title"))
	var sp: Control = Control.new()
	sp.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	head.add_child(sp)
	_load_error = UITheme.label("", "warning", "font_size_hud")
	_load_error.hide()
	head.add_child(_load_error)
	_progress.accessibility_name = "正在加载素材库"
	head.add_child(_progress)
	_refresh.tooltip_text = "刷新素材库"
	_refresh.accessibility_name = _refresh.tooltip_text
	_refresh.pressed.connect(refresh_requested.emit)
	head.add_child(_refresh)
	var imp: UIButton = UIButton.new("导入素材包", "primary", "folder-plus")
	imp.pressed.connect(open_import)
	head.add_child(imp)

	root.add_child(_load_view)
	_main.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_main.add_theme_constant_override("separation", UITheme.space(3))
	root.add_child(_main)

	var side_panel: UIPanel = UIPanel.new("card", {"pad_h": float(UITheme.space(3)), "pad_v": float(UITheme.space(3))})
	side_panel.custom_minimum_size = Vector2(UITheme.px(220), 0)
	_main.add_child(side_panel)
	var sidebar := VBoxContainer.new()
	sidebar.add_theme_constant_override("separation", UITheme.space(2))
	side_panel.add_child(sidebar)
	var side_scroll := ScrollContainer.new()
	side_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	side_scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_RESERVE
	side_scroll.follow_focus = true
	sidebar.add_child(side_scroll)
	_side = VBoxContainer.new()
	_side.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_side.add_theme_constant_override("separation", UITheme.space(1))
	side_scroll.add_child(_side)
	sidebar.resized.connect(func() -> void:
		side_scroll.custom_minimum_size.y = clampf(sidebar.size.y - UITheme.px(210), UITheme.px(96), _side.get_combined_minimum_size().y)
	)
	sidebar.add_child(UITheme.label("标签 · 点击预览素材", "text_muted", "font_size_hud"))
	_tag_search = _line("搜索标签（含单项）")
	_tag_search.tooltip_text = "默认显示至少命中两项的标签。结果完全相同的标签只显示一行，搜索可查看原词。"
	_tag_search.clear_button_enabled = true
	_tag_search.text_changed.connect(_show_tags)
	sidebar.add_child(_tag_search)
	_tags.accessibility_name = "按标签浏览素材"
	_tags.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_tags.custom_minimum_size.y = UITheme.px(96)
	_tags.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_tags.item_selected.connect(_open_tag)
	sidebar.add_child(_tags)

	var right: VBoxContainer = VBoxContainer.new()
	right.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	right.add_theme_constant_override("separation", UITheme.space(3))
	_main.add_child(right)
	var tools := HFlowContainer.new()
	tools.add_theme_constant_override("h_separation", UITheme.space(2))
	tools.add_theme_constant_override("v_separation", UITheme.space(1))
	right.add_child(tools)
	for label in ["名称升序", "名称降序", "数量从多到少", "数量从少到多", "类型正序", "类型倒序"]:
		_sort.add_item(label)
	_sort.accessibility_name = "素材库排序"
	_sort.tooltip_text = "数量按包内素材项数计算，含表情差分。类型按左侧分类排列。"
	_sort.item_selected.connect(func(_index: int) -> void:
		_scroll.scroll_vertical = 0
		_render_cards()
	)
	_edits.append(_sort)
	tools.add_child(_sort)
	_source = UISegmented.new(["全部来源", "含 AI", "未标 AI"])
	_source.selected.connect(func(_id: String, _idx: int) -> void: _change_filter(_kind))
	tools.add_child(_source)
	_select_all.pressed.connect(_select_visible.bind(false))
	_invert.pressed.connect(_select_visible.bind(true))
	_select_all.tooltip_text = "勾选当前筛选结果中可操作的素材库"
	_invert.tooltip_text = "反转当前筛选结果中的勾选状态"
	tools.add_child(_select_all)
	tools.add_child(_invert)
	_selection = UITheme.label("", "text_muted", "font_size_hud")
	_selection.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	tools.add_child(_selection)
	_enable.pressed.connect(func() -> void: batch_requested.emit(_selected_ids(), true))
	_disable.pressed.connect(func() -> void: batch_requested.emit(_selected_ids(), false))
	tools.add_child(_enable)
	tools.add_child(_disable)
	_status = UITheme.label("", "text_muted", "font_size_hud")
	_status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	right.add_child(_status)
	_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_RESERVE
	_scroll.follow_focus = true
	right.add_child(_scroll)
	_grid = GridContainer.new()
	_grid.columns = 3
	_grid.size_flags_vertical = Control.SIZE_SHRINK_BEGIN
	_grid.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_grid.add_theme_constant_override("h_separation", UITheme.space(3))
	_grid.add_theme_constant_override("v_separation", UITheme.space(3))
	_scroll.add_child(_grid)
	_scroll.resized.connect(_fit_grid)

	_build_dialog()
	_file_dialog = FileDialog.new()
	_file_dialog.file_mode = FileDialog.FILE_MODE_OPEN_DIR
	_file_dialog.access = FileDialog.ACCESS_FILESYSTEM
	_file_dialog.use_native_dialog = true
	_file_dialog.file_selected.connect(_request_preview)
	_file_dialog.dir_selected.connect(_request_preview)
	add_child(_file_dialog)


func _build_dialog() -> void:
	_dialog = UIModal.new("导入素材包", "选择 ZIP 或文件夹，预览素材和授权后确认入库", "folder-plus", Vector2(760, 700))
	add_child(_dialog)
	var body: VBoxContainer = _dialog.body
	var src_row: HBoxContainer = HBoxContainer.new()
	src_row.add_theme_constant_override("separation", UITheme.space(2))
	body.add_child(src_row)
	_src_edit = _line("素材包或文件夹路径")
	_src_edit.text_submitted.connect(_request_preview)
	_src_edit.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	src_row.add_child(_src_edit)
	var scan: UIButton = UIButton.new("预览", "secondary", "search")
	scan.pressed.connect(func() -> void: _request_preview(_src_edit.text))
	src_row.add_child(scan)
	var picks: HFlowContainer = HFlowContainer.new()
	picks.add_theme_constant_override("h_separation", UITheme.space(2))
	picks.add_theme_constant_override("v_separation", UITheme.space(2))
	body.add_child(picks)
	var zip: UIButton = UIButton.new("选择 ZIP", "primary", "archive")
	zip.pressed.connect(func() -> void: _pick_source(FileDialog.FILE_MODE_OPEN_FILE))
	picks.add_child(zip)
	var pick: UIButton = UIButton.new("选择文件夹", "secondary", "folder-open")
	pick.pressed.connect(func() -> void: _pick_source(FileDialog.FILE_MODE_OPEN_DIR))
	picks.add_child(pick)
	picks.add_child(_import_progress)

	_preview_lbl = UITheme.label(SOURCE_HINT, "text_muted", "font_size_hud")
	_preview_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	body.add_child(_preview_lbl)

	var grid: GridContainer = GridContainer.new()
	grid.columns = 2
	grid.add_theme_constant_override("h_separation", UITheme.space(4))
	grid.add_theme_constant_override("v_separation", UITheme.space(2))
	body.add_child(grid)
	_name_edit = _line("例如：江湖立绘包")
	_id_edit = _line("小写字母、数字、连字符，如 jianghu-pack")
	_license_edit = _line("例如 CC0-1.0 / CC-BY-4.0")
	_author_edit = _line("可选")
	grid.add_child(UIField.new("名称", _name_edit))
	grid.add_child(UIField.new("编号", _id_edit))
	grid.add_child(UIField.new("许可证", _license_edit, "可从素材清单读取"))
	grid.add_child(UIField.new("作者", _author_edit))
	_kind_seg = UISegmented.new(IMPORT_KINDS, 0)
	body.add_child(UIField.new("素材库类型", _kind_seg))

	body.add_child(_toggle_row("许可证不清楚，记为 unknown（公开发布会被拦截）", false, func(t: UIToggle) -> void: _unknown_chk = t))
	body.add_child(_toggle_row("同时导入未分类的素材", false, func(t: UIToggle) -> void: _unclassified_chk = t))
	_confirm_btn = _dialog.add_footer_button("确认入库", "primary", "check")
	_confirm_btn.disabled = true
	_confirm_btn.pressed.connect(_emit_confirm)
	_src_edit.text_changed.connect(func(_value: String) -> void: _clear_import_preview())
	for field in [_name_edit, _id_edit, _license_edit]:
		field.text_changed.connect(func(_value: String) -> void: _refresh_confirm())
	_unknown_chk.toggled.connect(func(_value: bool) -> void: _refresh_confirm())
	_unclassified_chk.toggled.connect(func(_value: bool) -> void: _refresh_confirm())


func _toggle_row(text: String, on: bool, bind: Callable) -> Control:
	var row: HBoxContainer = HBoxContainer.new()
	row.add_theme_constant_override("separation", UITheme.space(3))
	var lbl: Label = UITheme.label(text, "text_primary", "font_size_base")
	lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	row.add_child(lbl)
	var tg: UIToggle = UIToggle.new(on)
	tg.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	row.add_child(tg)
	bind.call(tg)
	return row


func _line(placeholder: String) -> LineEdit:
	var e: LineEdit = UIField.line(placeholder)
	_edits.append(e)
	UIInputStyle.apply(e)
	return e


func open_import() -> void:
	if _import_pending:
		return
	_src_edit.clear()
	_clear_import_preview()
	_dialog.open()


func _pick_source(mode: FileDialog.FileMode) -> void:
	if _import_pending:
		return
	_file_dialog.file_mode = mode
	_file_dialog.clear_filters()
	if mode == FileDialog.FILE_MODE_OPEN_FILE:
		_file_dialog.add_filter("*.zip", "ZIP 素材包")
	_file_dialog.popup_centered_ratio(0.6)


func _request_preview(path: String) -> void:
	var clean: String = path.strip_edges().trim_prefix("\"").trim_suffix("\"")
	if not clean.is_empty() and not _import_pending:
		import_preview_requested.emit(clean)


func _clear_import_preview() -> void:
	_import_progress.hide()
	_recognized = 0
	_unclassified = 0
	_licenses_complete = false
	_all_items_licensed = false
	_name_edit.clear()
	_id_edit.clear()
	_license_edit.clear()
	_author_edit.clear()
	_unknown_chk.set_pressed_no_signal(false)
	_unclassified_chk.set_pressed_no_signal(false)
	_preview_lbl.text = SOURCE_HINT
	_refresh_confirm()


func set_source(path: String) -> void:
	if _src_edit.text.strip_edges() != path:
		_clear_import_preview()
	_src_edit.text = path
	_recognized = 0
	_unclassified = 0
	_preview_lbl.text = "正在识别素材…"
	_import_progress.show()
	_refresh_confirm()


func set_preview(report: Dictionary, source: String = "") -> void:
	if not source.is_empty() and _src_edit.text.strip_edges() != source:
		return
	_import_progress.hide()
	if int(report.get("_status", 200)) != 200:
		_preview_lbl.text = "无法预览：" + str(report.get("error", ""))
		_refresh_confirm()
		return
	var counts: Dictionary = report.get("counts", {}) if typeof(report.get("counts")) == TYPE_DICTIONARY else {}
	var by_kind: Dictionary = counts.get("by_kind", {}) if typeof(counts.get("by_kind")) == TYPE_DICTIONARY else {}
	var parts: PackedStringArray = PackedStringArray()
	for k in by_kind.keys():
		parts.append("%s %d" % [ASSET_NAMES.get(k, k), int(by_kind[k])])
	var text: String = "将识别：%s。" % ("、".join(parts) if not parts.is_empty() else "没有可识别的素材")
	if int(counts.get("unclassified", 0)) > 0:
		text += " 另有 %d 个文件无法按文件名识别（会进入“待分类”）。" % int(counts.get("unclassified", 0))
	if int(counts.get("skipped", 0)) > 0:
		text += " 已忽略 %d 个不支持或不安全的文件。" % int(counts.get("skipped", 0))
	var lic: Variant = report.get("manifest_license")
	if lic != null and str(lic).to_lower() not in ["", "unknown", "none"] and _license_edit.text.strip_edges() == "":
		_license_edit.text = str(lic)
		text += " 已从 library.json 读取许可证。"
	elif bool(report.get("has_item_licenses", false)):
		text += " 已读取逐项授权。"
	if not bool(report.get("licenses_complete", false)):
		text += " 请填写缺失的授权，或确认记为 unknown。"
	_preview_lbl.text = text
	_preselect_kind(by_kind)
	_recognized = int(counts.get("recognized", 0))
	_unclassified = int(counts.get("unclassified", 0))
	_licenses_complete = bool(report.get("licenses_complete", false))
	_all_items_licensed = bool(report.get("all_items_licensed", false))
	if _name_edit.text.strip_edges() == "":
		_name_edit.text = str(report.get("suggested_name", ""))
	if _id_edit.text.strip_edges() == "":
		_id_edit.text = str(report.get("suggested_id", ""))
	if _author_edit.text.strip_edges() == "" and report.get("manifest_author") != null:
		_author_edit.text = str(report["manifest_author"])
	_refresh_confirm()


func _refresh_confirm() -> void:
	var include_unclassified: bool = _unclassified_chk.button_pressed
	var licensed: bool = _all_items_licensed if include_unclassified else _licenses_complete
	licensed = licensed or not _license_edit.text.strip_edges().is_empty() or _unknown_chk.button_pressed
	var has_items: bool = _recognized > 0 or (include_unclassified and _unclassified > 0)
	_confirm_btn.disabled = _import_pending or not has_items or not licensed or _id_edit.text.strip_edges().is_empty() or _name_edit.text.strip_edges().is_empty()


func set_import_pending(pending: bool) -> void:
	_import_pending = pending
	_import_progress.visible = pending
	_src_edit.editable = not pending
	_confirm_btn.text = "正在入库…" if pending else "确认入库"
	_refresh_confirm()


func _preselect_kind(by_kind: Dictionary) -> void:
	var group_of: Dictionary = {"portrait": "portrait", "background": "background", "cg": "cg", "bgm": "music", "ambient": "sfx", "sfx": "sfx", "voice": "voice"}
	var totals: Dictionary = {}
	for k in by_kind.keys():
		var group: String = str(group_of.get(str(k), ""))
		if group != "":
			totals[group] = int(totals.get(group, 0)) + int(by_kind[k])
	var best: String = ""
	for group in totals.keys():
		if best == "" or int(totals[group]) > int(totals[best]):
			best = str(group)
	if best == "":
		return
	for i in range(IMPORT_KINDS.size()):
		if str(IMPORT_KINDS[i]["id"]) == best:
			_kind_seg.select(i)
			return


func _emit_confirm() -> void:
	if _confirm_btn.disabled:
		return
	import_confirmed.emit({
		"source_dir": _src_edit.text.strip_edges(),
		"library_id": _id_edit.text.strip_edges(),
		"name": _name_edit.text.strip_edges(),
		"kind": _kind_seg.current_id(),
		"license_spdx": _license_edit.text.strip_edges(),
		"author": _author_edit.text.strip_edges(),
		"confirm_unknown_license": _unknown_chk.button_pressed,
		"include_unclassified": _unclassified_chk.button_pressed,
	})


func close_import() -> void:
	_dialog.close()


func set_import_error(text: String) -> void:
	_preview_lbl.text = text


func set_back_target(label: String, icon_name: String = "home") -> void:
	if _back_btn != null:
		_back_btn.text = label
		_back_btn.icon_name = icon_name


func reset_filters() -> bool:
	var filtered := _kind != "all" or _source.current_index != 0
	_kind = "all"
	_source.select(0)
	_scroll.scroll_vertical = 0
	if not _tag_search.text.is_empty():
		_tag_search.clear()
		_show_tags("")
	_pending_checks.clear()
	for check in _checks.values():
		check.set_pressed_no_signal(false)
	_update_selection()
	return filtered


func set_loading(loading: bool, failed := false) -> void:
	var cold := loading and _libraries.is_empty()
	_load_view.set_message("正在加载素材库…" if cold else "", cold)
	_main.visible = not cold
	_refresh.disabled = loading
	_load_error.visible = failed
	if failed:
		_load_error.text = "刷新失败，显示上次的结果" if not _libraries.is_empty() else "加载失败，请刷新重试"
		if _libraries.is_empty():
			set_libraries({"libraries": []}, _has_project)
	_update_selection()


func set_libraries(resp: Dictionary, has_project: bool = false) -> void:
	_has_project = has_project
	_tag_aliases = resp.get("tag_aliases", {})
	plan_libraries = resp.get("plan_libraries", [])
	_enable.text = "加入作品" if _has_project else "启用所选"
	_disable.text = "移出作品" if _has_project else "停用所选"
	var raw: Variant = resp.get("libraries", [])
	_libraries = raw.duplicate() if raw is Array else []
	if resp.is_empty():
		_shown.clear()
		set_process(false)
		return
	if has_project and not resp.has("plan_libraries"):
		for lib in _libraries:
			if lib is Dictionary and not lib.get("builtin", false) and lib.get("in_plan") == true:
				plan_libraries.append(lib.id)
	_libraries.append({"id": EffectManager.PACK_ID, "name": EffectManager.PACK_NAME, "builtin": true,
		"asset_count": EffectManager.CATALOG.size(),
		"kind": "stage_fx", "description": "可在「演出」中为片段插入特效。"})
	var cloud: Dictionary = FxPreview.HeadBubble.builtin_pack()
	if not cloud.is_empty():
		_libraries.append({"id": cloud.id, "name": cloud.name, "description": cloud.description,
			"asset_count": cloud.get("head_bubble", {}).get("icons", {}).size(),
			"kind": "stage_fx", "builtin": true, "playback_only": true})
	var unknown: int = int(resp.get("unknown_license_count", 0))
	_status.text = "选择本作品用于自动匹配的素材库，再到素材页匹配。内置立绘仅供手选。" if _has_project else ""
	if unknown > 0:
		_status.text += "有 %d 个库的授权待核实，使用其中未核实的素材会阻止公开发布。" % unknown
	_status.visible = not _status.text.is_empty()
	_render()


func _fit_grid() -> void:
	var columns := clampi(int(_grid.get_parent().size.x / UITheme.px(310)), 1, 3)
	_grid.columns = mini(columns, maxi(1, _grid.get_child_count()))


func _change_filter(kind: String) -> void:
	_kind = kind
	_scroll.scroll_vertical = 0
	_checks.clear()
	_pending_checks.clear()
	_render()


func _kind_rank(kind: String) -> int:
	for i in KIND_META.size():
		if KIND_META[i].id == kind:
			return i
	return KIND_META.size()


func _before(a: Dictionary, b: Dictionary) -> bool:
	var mode := _sort.selected
	if mode in [2, 3]:
		var diff := int(a.get("asset_count", 0)) - int(b.get("asset_count", 0))
		if diff != 0:
			return diff > 0 if mode == 2 else diff < 0
	if mode in [4, 5]:
		var diff := _kind_rank(a.get("kind", "")) - _kind_rank(b.get("kind", ""))
		if diff != 0:
			return diff < 0 if mode == 4 else diff > 0
	var cmp := str(a.get("name", "")).naturalnocasecmp_to(str(b.get("name", "")))
	if cmp == 0:
		return str(a.get("id", "")) < str(b.get("id", ""))
	return cmp > 0 if mode == 1 else cmp < 0


func _render() -> void:
	if _side == null:
		return
	_shown.clear()
	_tag_counts.clear()
	_tag_groups.clear()
	var signatures := {}
	var counts := {"all": 0}
	for lib in _libraries:
		if not lib is Dictionary:
			continue
		if _source.current_index != 0 and bool(lib.get("has_ai", false)) != (_source.current_index == 1):
			continue
		var kind := str(lib.get("kind", ""))
		counts.all += 1
		counts[kind] = counts.get(kind, 0) + 1
		if _kind != "all" and _kind != kind:
			continue
		_shown.append(lib)
		for tag in lib.get("tag_counts", {}):
			_tag_counts[tag] = _tag_counts.get(tag, 0) + int(lib.tag_counts[tag])
			# 结果集编号只在各自包内有效。分类或来源变化后重新比较可见的包。
			if not signatures.has(tag):
				signatures[tag] = []
			signatures[tag].append([_shown.size(), lib.get("tag_groups", {}).get(tag, tag)])
	var groups := {}
	for tag in signatures:
		if _tag_counts[tag] < 2:
			continue
		var key: Array = signatures[tag]
		if not groups.has(key):
			groups[key] = []
		groups[key].append(tag)
	for names in groups.values():
		var local: int = names.find_custom(func(t: String) -> bool: return t.to_utf8_buffer().size() > t.length())
		_tag_groups[names[maxi(local, 0)]] = names
	_tag_order = _tag_counts.keys()
	_tag_order.sort_custom(func(a: String, b: String) -> bool:
		return a < b if _tag_counts[a] == _tag_counts[b] else _tag_counts[a] > _tag_counts[b]
	)
	_show_tags(_tag_search.text)
	for child in _side.get_children():
		_side.remove_child(child)
		child.queue_free()
	_side.add_child(UITheme.label("分类", "text_muted", "font_size_hud"))
	for m in KIND_META:
		var id: String = str(m["id"])
		var n: int = counts.get(id, 0)
		var btn: UIButton = UIButton.new("%s  %d 组" % [str(m["label"]), n], "primary" if id == _kind else "ghost", str(m["icon"]))
		btn.alignment = HORIZONTAL_ALIGNMENT_LEFT
		btn.pressed.connect(_change_filter.bind(id))
		_side.add_child(btn)
	_render_cards()


func _render_cards() -> void:
	_pending_checks.append_array(_selected_ids())
	_checks.clear()
	_actions.clear()
	_shown.sort_custom(_before)
	for child in _grid.get_children():
		_grid.remove_child(child)
		child.queue_free()
	if _shown.is_empty():
		_grid.add_child(UIEmptyState.new("library", "暂无匹配的素材库", "试试其他分类或来源，也可以导入素材包。"))
	_append_cards(9)
	_fit_grid()


func _process(_delta: float) -> void:
	_append_cards(4)


func _append_cards(count: int) -> void:
	var first := _grid.get_child_count()
	for index in range(first, mini(first + count, _shown.size())):
		var lib: Dictionary = _shown[index]
		_grid.add_child(_make_card(lib))
		var id := str(lib.get("id", ""))
		if id in _pending_checks and _checks.has(id):
			_checks[id].set_pressed_no_signal(true)
			_pending_checks.erase(id)
	var more := _grid.get_child_count() < _shown.size()
	set_process(more and is_visible_in_tree())
	if not more:
		_pending_checks.clear()
	_update_selection()


func _show_tags(query: String) -> void:
	_tags.clear()
	query = query.strip_edges().to_lower().replace("_", " ").replace("-", " ")
	var alias: String = _tag_aliases.get(query, "")
	for tag in _tag_order:
		if query.is_empty():
			if not _tag_groups.has(tag):
				continue
		elif not alias.is_empty() and tag != alias:
			continue
		elif alias.is_empty() and not tag.containsn(query):
			continue
		var i := _tags.add_item("%s  ·  %d" % [tag, _tag_counts[tag]])
		_tags.set_item_metadata(i, tag)
		var names: Array = _tag_groups.get(tag, [])
		if names.size() > 1:
			_tags.set_item_tooltip(i, "相同结果  " + " · ".join(names))
	if _tags.item_count == 0:
		var empty := "可搜索单项标签" if query.is_empty() and not _tag_order.is_empty() else "暂无匹配标签"
		_tags.set_item_disabled(_tags.add_item(empty), true)


func _open_tag(index: int) -> void:
	var tag: String = _tags.get_item_metadata(index)
	var libraries := {}
	for lib in _shown:
		if lib.get("tag_counts", {}).has(tag):
			libraries[lib.id] = lib.name
	_tags.deselect_all()
	browse_requested.emit({"tag": tag, "libraries": libraries, "title": "标签 · " + tag})


func _selected_ids() -> Array:
	return _checks.keys().filter(func(id: String) -> bool: return _checks[id].button_pressed)


func _select_visible(invert: bool) -> void:
	var select := _selected_ids().size() < _checks.size()
	for check in _checks.values():
		check.set_pressed_no_signal(not check.button_pressed if invert else select)
	_update_selection()


func _update_selection() -> void:
	var selected := _selected_ids()
	var n := selected.size()
	_progress.visible = _main.visible and (_refresh.disabled or is_processing())
	_select_all.disabled = _checks.is_empty() or is_processing()
	_invert.disabled = _select_all.disabled
	_select_all.text = "取消全选" if n > 0 and n == _checks.size() else "全选"
	_selection.text = "已选 %d 组" % n
	_enable.visible = n > 0
	_disable.visible = n > 0
	var key := "in_plan" if _has_project else "enabled"
	var active := 0
	for lib in _shown:
		if lib.get("id") in selected and lib.get(key, true):
			active += 1
	var locked := _saving or _refresh.disabled or _load_error.visible
	for action in _actions:
		action.disabled = locked
	_enable.disabled = locked or is_processing() or active == n
	_disable.disabled = locked or is_processing() or active == 0


func set_saving(saving: bool) -> void:
	_saving = saving
	_update_selection()


func _make_card(lib: Dictionary) -> Control:
	var panel: UIPanel = UIPanel.new("card", {"pad_h": float(UITheme.space(3)), "pad_v": float(UITheme.space(3))})
	panel.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	var col: VBoxContainer = VBoxContainer.new()
	col.add_theme_constant_override("separation", UITheme.space(2))
	panel.add_child(col)
	var head: HBoxContainer = HBoxContainer.new()
	head.add_theme_constant_override("separation", UITheme.space(2))
	col.add_child(head)
	var name_lbl: Label = UITheme.label(str(lib.get("name", lib.get("id", ""))), "text_primary", "font_size_base", true, "title")
	name_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	name_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	name_lbl.max_lines_visible = 2
	name_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	name_lbl.tooltip_text = name_lbl.text
	var lib_id: String = str(lib.get("id", ""))
	var builtin: bool = bool(lib.get("builtin", false))
	var available: bool = lib.get("exists", true) and not lib.get("scan_error", false)
	var selectable := available
	if _has_project:
		selectable = lib.get("in_plan") == true or (lib.get("in_plan") != null and available and lib.get("enabled", true))
	if not builtin and selectable:
		var check := CheckBox.new()
		check.accessibility_name = "勾选" + name_lbl.text
		check.tooltip_text = "勾选后可批量操作"
		UIInputStyle.apply(check)
		check.toggled.connect(func(_on: bool) -> void: _update_selection())
		_checks[lib_id] = check
		head.add_child(check)
	head.add_child(name_lbl)
	if builtin:
		head.add_child(UIChip.new("内置", "info"))
	elif not _has_project:
		var tg: UIToggle = UIToggle.new(bool(lib.get("enabled", true)))
		_actions.append(tg)
		tg.accessibility_name = "全局启用" + name_lbl.text
		tg.tooltip_text = "全局启用后可参与作品素材匹配"
		tg.toggled.connect(func(on: bool) -> void: enabled_toggled.emit(lib_id, on))
		head.add_child(tg)
	if lib.get("kind") == "stage_fx":
		var detail := UITheme.label("%d 项 · %s" % [int(lib.asset_count), lib.description], "text_muted", "font_size_hud")
		detail.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		detail.size_flags_vertical = SIZE_EXPAND_FILL
		col.add_child(detail)
		var stage := lib_id == EffectManager.PACK_ID
		var button := UIButton.new("浏览特效库" if stage else "预览气泡", "secondary", "play")
		button.size_flags_horizontal = SIZE_SHRINK_BEGIN
		button.pressed.connect(func() -> void:
			var dialog: UIModal = FxLibrary.new() if stage else FxPreview.new(lib)
			add_child(dialog)
			dialog.restore_focus_on_close(button)
			dialog.closed.connect(dialog.queue_free)
			dialog.open()
		)
		col.add_child(button)
		return panel
	var chips := HFlowContainer.new()
	chips.add_theme_constant_override("h_separation", UITheme.space(1))
	chips.add_theme_constant_override("v_separation", UITheme.space(1))
	col.add_child(chips)
	var kind_label: String = str(lib.get("kind", ""))
	if kind_label in ["fx", "preset"]:
		kind_label = "旧版素材库"
	for m in KIND_META:
		if str(m["id"]) == kind_label:
			kind_label = str(m["label"])
	var unit: String = {"music": "首", "sfx": "条", "background": "张"}.get(lib.get("kind"), "项") if builtin else "项"
	chips.add_child(UIChip.new("%s · %d %s" % [kind_label, int(lib.get("asset_count", 0)), unit], "neutral"))
	if lib.get("has_ai", false):
		chips.add_child(UIChip.new("含 AI", "info"))
	var lic: String = str(lib.get("license", "unknown"))
	chips.add_child(UIChip.new(lic, "warning" if lic.to_lower() == "unknown" else "success"))
	if builtin and lib.has("sfx_count"):
		col.add_child(UITheme.label("自动补齐作品缺少的音效", "text_muted", "font_size_hud"))
	elif builtin and lib.has("background_count"):
		col.add_child(UITheme.label("按地点自动补齐背景", "text_muted", "font_size_hud"))
	elif builtin and lib.get("kind") == "portrait":
		col.add_child(UITheme.label("%d 套 · 定妆照与表情仅供手选" % int(lib.get("portrait_count", 0)), "text_muted", "font_size_hud"))
	elif builtin:
		var state: String = "默认用于作品缺曲时" if bool(lib.get("enabled", true)) else "本作品已关闭内置配乐"
		col.add_child(UITheme.label(state, "text_muted", "font_size_hud"))
	else:
		_add_plan_row(col, lib)
	if not bool(lib.get("exists", true)):
		chips.add_child(UIChip.new("目录丢失", "danger"))
	elif lib.get("scan_error", false):
		chips.add_child(UIChip.new("读取失败", "danger"))
	var actions := HFlowContainer.new()
	actions.size_flags_vertical = Control.SIZE_EXPAND | Control.SIZE_SHRINK_END
	col.add_child(actions)
	var preview := UIButton.new("预览素材", "secondary", "eye")
	preview.disabled = not available
	preview.pressed.connect(browse_requested.emit.bind({"library": lib_id, "title": name_lbl.text}))
	actions.add_child(preview)
	if not builtin and not _has_project:
		var rm := UIButton.new("移除", "ghost", "trash-2")
		_actions.append(rm)
		rm.tooltip_text = "只移除登记，不删除磁盘上的文件"
		rm.pressed.connect(remove_requested.emit.bind(lib_id))
		actions.add_child(rm)
	return panel


func _add_plan_row(col: VBoxContainer, lib: Dictionary) -> void:
	var lib_id: String = str(lib.get("id", ""))
	var plan_row: HBoxContainer = HBoxContainer.new()
	plan_row.add_theme_constant_override("separation", UITheme.space(2))
	col.add_child(plan_row)
	if _has_project and lib.get("in_plan") != null:
		var used: bool = bool(lib.get("in_plan"))
		var plan_tg: UIToggle = UIToggle.new(used)
		plan_tg.accessibility_name = "本作品使用" + str(lib.get("name", lib_id))
		var enabled: bool = lib.get("enabled", true)
		if _checks.has(lib_id):
			_actions.append(plan_tg)
		else:
			plan_tg.disabled = true
		plan_tg.tooltip_text = "仅对本作品生效" if enabled else "请先到大厅的素材库全局启用"
		plan_tg.toggled.connect(func(on: bool) -> void: plan_toggled.emit(lib_id, on))
		plan_row.add_child(plan_tg)
		var state := "用于本作品" if used else "本作品未使用"
		plan_row.add_child(UITheme.label(state if enabled else "全局已停用", "info" if used and enabled else "text_muted", "font_size_hud"))
	else:
		plan_row.add_child(UITheme.label("在工坊的「素材 → 素材库」中选用", "text_muted", "font_size_hud"))


func refresh_theme() -> void:
	if _bg == null:
		return
	_bg.color = UITheme.col("bg_primary")
	_tags.add_theme_font_override("font", UITheme.font())
	_tags.add_theme_font_size_override("font_size", UITheme.fsize("font_size_hud"))
	_tags.add_theme_constant_override("v_separation", UITheme.space(2))
	_tags.add_theme_color_override("font_color", UITheme.col("text_primary"))
	_tags.add_theme_stylebox_override("panel", StyleBoxEmpty.new())
	for e in _edits:
		if is_instance_valid(e):
			UIInputStyle.apply(e)
	if not _libraries.is_empty():
		_render()
