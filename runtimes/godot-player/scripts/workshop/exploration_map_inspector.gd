extends VBoxContainer

const MapCanvas = preload("res://scripts/ui/ui_exploration_map.gd")
const ReferencePicker = preload("res://scripts/workshop/image_reference_picker.gd")
const AUTO_REFERENCE_LABEL := "自动 · 项目背景"

signal generate_requested(params: Dictionary)
signal preview_requested(candidate: String)
signal apply_requested(sha256: String, positions: Dictionary, candidate: String)
signal style_reference_preview_requested(choice: Dictionary, revision: int, picker: Control)
signal image_requested(title: String, texture: Texture2D, background: String)
signal area_requested(area: String)
signal organize_requested(params: Dictionary)
signal organizer_opened(dialog: UIModal)
signal new_area_requested(parent: String, locations: Array, can_move_artwork: bool)

var project_id: String
var _area := "root"
var _area_picker: OptionButton
var _add_area: UIButton
var _organize: UIButton
var _search := LineEdit.new()
var _pending := CheckBox.new()
var _recommend: UIButton
var _organization: Dictionary = {}
var _sha256: String
var _candidate: String
var _locations: Array = []
var _catalog: Array = []
var _reference_choices: Array = []
var _positions: Dictionary = {}
var _draft_positions: Dictionary = {}
var _location_checks: Dictionary = {}
var _layout_scroll: ScrollContainer
var _columns: BoxContainer
var _left_panel: UIPanel
var _right_panel: UIPanel
var _settings_scroll: ScrollContainer
var _settings_inset: MarginContainer
var _generation_bar: HFlowContainer
var _empty: UIEmptyState
var _settings: VBoxContainer
var _calibration: VBoxContainer
var _calibration_list: ItemList
var _calibration_btn: UIButton
var _clear_marks: UIButton
var _preview: Control
var _artwork: Texture2D
var _canvas: MapCanvas
var _candidate_picker: OptionButton
var _check_list: VBoxContainer
var _selected_count: Label
var _select_all: UIButton
var _select_none: UIButton
var _invert: UIButton
var _reference_slot: VBoxContainer
var _reference: ReferencePicker
var _style: TextEdit
var _geography: TextEdit
var _count: OptionButton
var _generate: UIButton
var _zoom: UIButton
var _apply: UIButton
var _status: Label
var _busy: bool
var _loaded: bool


func _init(pid: String) -> void:
	project_id = pid
	name = "ExplorationMapWorkspace"
	size_flags_vertical = Control.SIZE_EXPAND_FILL
	size_flags_horizontal = Control.SIZE_EXPAND_FILL
	add_to_group(UITheme.GROUP)

	var area_bar := HFlowContainer.new()
	area_bar.add_theme_constant_override("h_separation", UITheme.space(1))
	area_bar.add_theme_constant_override("v_separation", UITheme.space(1))
	add_child(area_bar)
	_area_picker = OptionButton.new()
	_area_picker.fit_to_longest_item = false
	_area_picker.clip_text = true
	_area_picker.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_area_picker.custom_minimum_size.y = UITheme.px(40)
	_area_picker.item_selected.connect(func(index: int) -> void:
		area_requested.emit(str(_area_picker.get_item_metadata(index)))
	)
	area_bar.add_child(_area_picker)
	_organize = _toolbar_button(area_bar, "智能整理地图", "sparkles", _open_organizer)
	_add_area = _toolbar_button(area_bar, "新建子地图", "plus", func() -> void:
		var locations: Array = []
		for row in _catalog:
			var id: String = row["id"]
			if _location_checks[id].visible and _location_checks[id].button_pressed and row.get("kind") != "area":
				locations.append(id)
		new_area_requested.emit(_area, locations, _artwork != null and _candidate.is_empty())
	)

	_layout_scroll = ScrollContainer.new()
	_layout_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_layout_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	_layout_scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_RESERVE
	_layout_scroll.follow_focus = true
	add_child(_layout_scroll)
	_columns = BoxContainer.new()
	_columns.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_columns.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_layout_scroll.add_child(_columns)

	_left_panel = UIPanel.new("card")
	_columns.add_child(_left_panel)
	var form := VBoxContainer.new()
	form.add_theme_constant_override("separation", UITheme.space(2))
	_left_panel.add_child(form)
	_settings_scroll = ScrollContainer.new()
	_settings_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_settings_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	_settings_scroll.follow_focus = true
	form.add_child(_settings_scroll)
	_settings_inset = MarginContainer.new()
	_settings_inset.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_settings_scroll.add_child(_settings_inset)
	var left := VBoxContainer.new()
	_settings_inset.add_child(left)
	_build_settings(left)
	_build_calibration(left)
	_build_generation_bar(form)

	_right_panel = UIPanel.new("card")
	_right_panel.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_columns.add_child(_right_panel)
	var result := VBoxContainer.new()
	result.add_theme_constant_override("separation", UITheme.space(2))
	_right_panel.add_child(result)
	var toolbar := HFlowContainer.new()
	toolbar.add_theme_constant_override("h_separation", UITheme.space(1))
	toolbar.add_theme_constant_override("v_separation", UITheme.space(1))
	result.add_child(toolbar)
	_candidate_picker = OptionButton.new()
	_candidate_picker.fit_to_longest_item = false
	_candidate_picker.clip_text = true
	_candidate_picker.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_candidate_picker.custom_minimum_size.y = UITheme.px(40)
	_candidate_picker.item_selected.connect(func(index: int) -> void:
		preview_requested.emit(str(_candidate_picker.get_item_metadata(index)))
	)
	toolbar.add_child(_candidate_picker)
	_zoom = _toolbar_button(toolbar, "查看大图", "image", _open_image)
	_calibration_btn = _toolbar_button(toolbar, "校准落点", "map", _toggle_calibration)
	var preview_panel := UIPanel.new("inset")
	preview_panel.size_flags_vertical = Control.SIZE_EXPAND_FILL
	preview_panel.clip_contents = true
	result.add_child(preview_panel)
	_preview = Control.new()
	_preview.resized.connect(_fit_map_preview)
	preview_panel.add_child(_preview)
	_empty = UIEmptyState.new("map", "还没有地图底图", "选择地点后生成地图候选。")
	_empty.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_empty._desc.custom_minimum_size.x = 0
	_preview.add_child(_empty)
	_empty.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

	var footer := HFlowContainer.new()
	footer.alignment = FlowContainer.ALIGNMENT_END
	footer.add_theme_constant_override("h_separation", UITheme.space(2))
	footer.add_theme_constant_override("v_separation", UITheme.space(1))
	result.add_child(footer)
	_status = UITheme.label("", "text_muted", "font_size_hud")
	_status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_status.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	_status.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_status.size_flags_vertical = Control.SIZE_FILL
	footer.add_child(_status)
	_apply = UIButton.new("应用到故事包", "primary", "check")
	_apply.pressed.connect(func() -> void:
		apply_requested.emit(_sha256, _positions.duplicate(true), _candidate)
	)
	footer.add_child(_apply)

	_layout_scroll.resized.connect(_fit_workspace)
	refresh_theme()
	set_status("正在读取作品地点…", true)


func _build_settings(parent: VBoxContainer) -> void:
	_settings = VBoxContainer.new()
	_settings.add_theme_constant_override("separation", UITheme.space(1))
	parent.add_child(_settings)
	_selected_count = UITheme.label("地图地点", "text_primary", "font_size_base", true)
	_settings.add_child(_selected_count)
	_search.placeholder_text = "搜索地点、别称、区域或场景"
	_search.clear_button_enabled = true
	_search.text_changed.connect(func(_query: String) -> void:
		_filter_locations()
		_filter_marks()
	)
	parent.add_child(_search)
	parent.move_child(_search, 0)
	_pending.text = "只看待确认地点"
	_pending.toggled.connect(func(_on: bool) -> void: _filter_locations())
	_settings.add_child(_pending)
	var quick := HFlowContainer.new()
	_settings.add_child(quick)
	_select_all = _toolbar_button(quick, "全选", "", _select_locations.bind("all"))
	_select_none = _toolbar_button(quick, "清空", "", _select_locations.bind("none"))
	_invert = _toolbar_button(quick, "反选", "", _select_locations.bind("invert"))
	_recommend = _toolbar_button(quick, "推荐", "", _select_locations.bind("recommended"))
	_recommend.tooltip_text = "优先选择有拜访的地点、区域入口和高频场景，可继续手动调整"

	_check_list = VBoxContainer.new()
	_check_list.add_theme_constant_override("separation", 0)
	_settings.add_child(_check_list)
	_style = _description(_settings, "地图画风")
	_geography = _description(_settings, "区域和地理关系")
	_geography.placeholder_text = "例如：客栈临河，山门在渡口北面"
	_reference_slot = VBoxContainer.new()
	_settings.add_child(_reference_slot)


func _build_generation_bar(parent: VBoxContainer) -> void:
	_generation_bar = HFlowContainer.new()
	_generation_bar.add_theme_constant_override("h_separation", UITheme.space(2))
	_generation_bar.add_theme_constant_override("v_separation", UITheme.space(1))
	parent.add_child(_generation_bar)
	_count = OptionButton.new()
	_count.custom_minimum_size.y = UITheme.px(44)
	for count in [1, 2, 4]:
		_count.add_item("%d 张" % count, count)
	_generation_bar.add_child(_count)
	_generate = UIButton.new("生成地图候选", "primary", "sparkles")
	_generate.custom_minimum_size.y = UITheme.px(44)
	_generate.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_generate.pressed.connect(_generate_candidates)
	_generation_bar.add_child(_generate)


func _build_calibration(parent: VBoxContainer) -> void:
	_calibration = VBoxContainer.new()
	_calibration.add_theme_constant_override("separation", UITheme.space(2))
	parent.add_child(_calibration)
	_calibration.hide()
	var help := UITheme.label(
		"选中地点后，点击图中对应的建筑或地标。Ctrl 或 Shift 可选多个地点，共用一个落点。",
		"text_muted", "font_size_hud"
	)
	help.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_calibration.add_child(help)
	_calibration_list = ItemList.new()
	_calibration_list.select_mode = ItemList.SELECT_MULTI
	_calibration_list.custom_minimum_size.y = UITheme.px(310)
	_calibration_list.add_theme_constant_override("v_separation", UITheme.space(2))
	_calibration_list.item_selected.connect(func(_index: int) -> void: _refresh_calibration())
	_calibration_list.multi_selected.connect(func(_index: int, _selected: bool) -> void:
		_refresh_calibration()
	)
	_calibration.add_child(_calibration_list)
	_clear_marks = _toolbar_button(_calibration, "移除所选落点", "", _remove_selected_marks)


func _toolbar_button(parent: Container, title: String, icon: String, action: Callable) -> UIButton:
	var button := UIButton.new(title, "secondary", icon)
	button.custom_minimum_size.y = UITheme.px(40)
	button.pressed.connect(action)
	parent.add_child(button)
	return button


func _description(parent: VBoxContainer, label: String) -> TextEdit:
	parent.add_child(UITheme.label(label, "text_muted", "font_size_hud"))
	var field := TextEdit.new()
	field.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	UIInputStyle.apply(field)
	parent.add_child(field)
	return field


func _select_locations(mode: String) -> void:
	for row: CheckBox in _location_checks.values():
		if row.visible:
			row.set_pressed_no_signal(mode == "all" or (mode == "invert" and not row.button_pressed)
				or (mode == "recommended" and row.get_meta("recommended", true)))
	_refresh_controls()


func _filter_locations() -> void:
	var query := _search.text.strip_edges()
	for check: CheckBox in _location_checks.values():
		check.visible = (not _pending.button_pressed or check.get_meta("pending", false)) and (
			query.is_empty() or check.tooltip_text.findn(query) >= 0)
	_refresh_controls()


func _summary(parent: Container, caption: String) -> void:
	var line := UITheme.label(caption, "text_muted", "font_size_hud")
	line.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	parent.add_child(line)


func _open_organizer() -> void:
	var dialog := UIModal.new("智能整理地图", "只改变地图分区和显示，保留剧情与原始落点。应用到故事包后生效。", "map", Vector2(660, 580))
	organizer_opened.emit(dialog)
	dialog.closed.connect(dialog.queue_free)
	var submit := func(payload: Dictionary) -> void:
		payload["revision"] = _organization["revision"]
		payload["area"] = _area
		dialog.close()
		organize_requested.emit(payload)
	var selected: Array = []
	var names := {}
	for row in _catalog:
		if row.get("kind") == "area":
			continue
		var id: String = row["id"]
		names[id] = row["name"]
		var check: CheckBox = _location_checks[id]
		if check.visible and check.button_pressed:
			selected.append(id)
	var describe := func(ids: Array) -> String:
		return "、".join(ids.map(func(id: String) -> String: return names[id]))
	var moves: Array = _organization.get("region_moves", [])
	if not moves.is_empty():
		_toolbar_button(dialog.body, "按原文归入以下区域", "map", submit.bind({"action": "regions"}))
		for move in moves:
			_summary(dialog.body, "%s  ·  %s" % [move["name"], describe.call(move["ids"])])
	elif _area == "root":
		_summary(dialog.body, "暂无可自动分区的地点。已选底图和手动归属会保留，其他地点可筛选「待确认」后批量移动。")
	for suggestion in _organization.get("suggestions", []):
		var ids: Array = suggestion["ids"]
		_summary(dialog.body, "可能属于同一地标  ·  " + describe.call(ids))
		var merge := _toolbar_button(dialog.body, "确认共用地标 · " + suggestion["name"], "",
			submit.bind({"action": "merge", "location_ids": ids}))
		merge.clip_text = true
	_summary(dialog.body, "当前筛选中勾选了 %d 个剧情地点" % selected.size())
	if not selected.is_empty():
		_summary(dialog.body, describe.call(selected))
		var actions := HFlowContainer.new()
		dialog.body.add_child(actions)
		if selected.size() > 1:
			_toolbar_button(actions, "合并为一个地标", "", submit.bind({"action": "merge", "location_ids": selected}))
		if _catalog.any(func(row: Dictionary) -> bool: return row["id"] in selected and not row.get("group", []).is_empty()):
			_toolbar_button(actions, "拆出所选地点", "", submit.bind({"action": "split", "location_ids": selected}))
		if _area_picker.item_count > 1:
			var targets := OptionButton.new()
			targets.fit_to_longest_item = false
			targets.clip_text = true
			UIInputStyle.apply(targets)
			for index in range(_area_picker.item_count):
				var id: String = _area_picker.get_item_metadata(index)
				if id != _area:
					targets.add_item(_area_picker.get_item_text(index))
					targets.set_item_metadata(targets.item_count - 1, id)
			dialog.body.add_child(targets)
			_toolbar_button(dialog.body, "移动到所选区域", "", func() -> void:
				submit.call({"action": "move", "location_ids": selected,
					"target": targets.get_item_metadata(targets.selected)})
			)
	if _organization.get("can_undo", false):
		dialog.add_footer_button("撤销上次整理", "secondary", "").pressed.connect(submit.bind({"action": "undo"}))
	dialog.add_footer_button("关闭", "secondary", "").pressed.connect(dialog.close)
	dialog.open()


func _generate_candidates() -> void:
	var location_ids: Array = []
	for id in _location_checks:
		if _location_checks[id].button_pressed:
			location_ids.append(id)
	generate_requested.emit({
		"area": _area,
		"location_ids": location_ids,
		"style": _style.text,
		"geography": _geography.text,
		"reference": _reference.selection(),
		"count": _count.get_selected_id(),
	})


func show_map(data: Dictionary, artwork: Texture2D) -> void:
	_organization = data
	var area := str(data.get("area", "root"))
	if area != _area:
		_area = area
		_loaded = false
		_catalog = []
		_search.clear()
		_pending.set_pressed_no_signal(false)
		_set_calibrating(false)
		_layout_scroll.scroll_vertical = 0
	_update_area_picker(data.get("areas", [{"id": "root", "name": "总地图", "parent_id": null}]))
	_locations = data.get("locations", [])
	_candidate = str(data.get("candidate", ""))
	_sha256 = str(data.get("sha256", ""))
	_artwork = artwork
	if not _loaded:
		_style.text = str(data.get("style", ""))
		_geography.text = str(data.get("geography", ""))
	var catalog: Array = data.get("catalog", [])
	if not _loaded or catalog != _catalog:
		_refresh_location_checks(catalog)
		_catalog = catalog
		_pending.visible = _area == "root"
		_filter_locations()
	_loaded = true
	var reference_choices: Array = data.get("style_references", [])
	if _reference == null:
		_reference = ReferencePicker.new(reference_choices, AUTO_REFERENCE_LABEL, "本体图片")
		_reference.preview_requested.connect(style_reference_preview_requested.emit.bind(_reference))
		_reference_slot.add_child(_reference)
		UIInputStyle.apply(_reference._options)
	elif reference_choices != _reference_choices:
		_reference.update_project_references(reference_choices, AUTO_REFERENCE_LABEL)
	_reference_choices = reference_choices

	var saved: Dictionary = _draft_positions.get(_draft_key(_sha256), data.get("positions", {}))
	_positions = {}
	for row in _locations:
		if saved.has(row["id"]):
			_positions[row["id"]] = saved[row["id"]]
	_candidate_picker.clear()
	_candidate_picker.add_item("当前选用")
	_candidate_picker.set_item_metadata(0, "")
	_candidate_picker.tooltip_text = ""
	for row in data.get("candidates", []):
		var index: int = _candidate_picker.item_count
		_candidate_picker.add_item("候选 %d" % index)
		_candidate_picker.set_item_metadata(index, row["id"])
		_candidate_picker.get_popup().set_item_tooltip(index, str(row["model"]))
		if row["id"] == _candidate:
			_candidate_picker.select(index)
			_candidate_picker.tooltip_text = str(row["model"])

	if _canvas != null:
		_preview.remove_child(_canvas)
		_canvas.queue_free()
	_canvas = null
	_empty.visible = artwork == null
	_empty._desc.text = "请先生成有地点的章节。" if _location_checks.is_empty() else "选择地点后生成地图候选。"
	if artwork != null:
		_canvas = MapCanvas.new(artwork, Vector2.ZERO)
		_canvas.position_chosen.connect(_on_map_click)
		_preview.add_child(_canvas)
		_fit_map_preview()
	else:
		_set_calibrating(false)

	_filter_marks()
	var note: String = ""
	if artwork != null:
		if data.get("applied", false):
			note = "已应用到故事包。"
		else:
			note = "选择地点后点击图中地标。" if _calibration.visible else "点击图片查看大图。"
		note += " 已定位 %d / %d 个地点。" % [_positions.size(), _locations.size()]
		if data.get("anchor_status") == "unavailable":
			note += " 自动定位需要支持图像输入的模型。"
		elif data.get("anchor_status") == "unmatched":
			note += " 成图中暂未辨认出地标。"
	set_status(note)


func _update_area_picker(areas: Array) -> void:
	var names: Dictionary = {}
	var parents: Dictionary = {}
	for row: Dictionary in areas:
		names[row["id"]] = row["name"]
		parents[row["id"]] = row.get("parent_id")
	_area_picker.clear()
	for row: Dictionary in areas:
		var id: String = row["id"]
		var labels := PackedStringArray([names[id]])
		var parent: Variant = parents[id]
		while parent is String and names.has(parent):
			labels.insert(0, names[parent])
			parent = parents[parent]
		var index := _area_picker.item_count
		_area_picker.add_item(" / ".join(labels))
		_area_picker.set_item_metadata(index, id)
		if id == _area:
			_area_picker.select(index)
			_area_picker.tooltip_text = " / ".join(labels)


func selected_area() -> String:
	return _area


func _draft_key(digest: String) -> String:
	return _area + "/" + digest


func mark_applied(sha256: String) -> void:
	_draft_positions.erase(_draft_key(sha256))


func can_refresh() -> bool:
	return not _busy


func selected_candidate() -> String:
	return _candidate


func _refresh_location_checks(catalog: Array) -> void:
	var checked: Dictionary = {}
	if _loaded:
		for id in _location_checks:
			checked[id] = _location_checks[id].button_pressed
	else:
		for row in _locations:
			checked[row["id"]] = _artwork != null or row.get("recommended", true)
	for node in _check_list.get_children():
		_check_list.remove_child(node)
		node.queue_free()
	_location_checks.clear()
	for row in catalog:
		var check := CheckBox.new()
		check.text = str(row["name"])
		check.set_meta("recommended", row.get("recommended", true))
		check.set_meta("pending", row.get("pending", false))
		if not row.get("group", []).is_empty():
			check.text += " · 共用地标"
		if row.get("has_visits", false):
			check.text += " · 拜访 %d" % int(row.get("visits", 1))
		check.clip_text = true
		_style_location_check(check)
		var scenes := PackedStringArray(row.get("scene_titles", []))
		check.tooltip_text = "\n".join([check.text, " / ".join(row.get("regions", [])),
			str(row.get("landmark", "")), "、".join(row.get("aliases", [])),
			str(row.get("description", "")), "、".join(scenes)]).strip_edges()
		check.set_pressed_no_signal(checked.get(row["id"], _artwork == null and row.get("recommended", false)))
		check.toggled.connect(func(_pressed: bool) -> void: _refresh_controls())
		_check_list.add_child(check)
		_location_checks[row["id"]] = check


func _open_image() -> void:
	if _artwork != null:
		_zoom.grab_focus()
		image_requested.emit("探索大地图", _artwork, "dark")


func _toggle_calibration() -> void:
	_set_calibrating(not _calibration.visible)
	if _calibration.visible:
		_calibration_list.grab_focus()
		_status.text = "选择地点后，在地图上点击实际地标。"
	else:
		_status.text = "已校准 %d / %d 个地点。" % [_positions.size(), _locations.size()]


func _set_calibrating(enabled: bool) -> void:
	_calibration.visible = enabled
	_settings.visible = not enabled
	_generation_bar.visible = not enabled
	_settings_scroll.scroll_vertical = 0
	_calibration_btn.text = "完成校准" if enabled else "校准落点"
	_calibration_list.deselect_all()
	_organize.disabled = enabled or _busy or not _organization.has("revision")
	_refresh_calibration()


func _on_map_click(point: Vector2) -> void:
	if _busy:
		return
	if not _calibration.visible:
		_open_image()
		return
	var selected: PackedInt32Array = _calibration_list.get_selected_items()
	if selected.is_empty():
		_status.text = "请先在左侧选择要校准的地点。"
		return
	for index in selected:
		_positions[_calibration_list.get_item_metadata(index)["id"]] = [point.x, point.y]
	_calibration_list.deselect_all()
	_save_draft_marks()


func _remove_selected_marks() -> void:
	for index in _calibration_list.get_selected_items():
		_positions.erase(_calibration_list.get_item_metadata(index)["id"])
	_calibration_list.deselect_all()
	_save_draft_marks()


func _save_draft_marks() -> void:
	_draft_positions[_draft_key(_sha256)] = _positions.duplicate(true)
	_update_marks()
	_status.text = "已校准 %d / %d 个地点。应用到故事包后生效。" % [_positions.size(), _locations.size()]


func _filter_marks() -> void:
	_calibration_list.clear()
	var query := _search.text.strip_edges()
	for row in _locations:
		var check: CheckBox = _location_checks.get(row["id"])
		if not query.is_empty() and (check == null or check.tooltip_text.findn(query) < 0):
			continue
		var index := _calibration_list.add_item("")
		_calibration_list.set_item_metadata(index, row)
	_update_marks()


func _update_marks() -> void:
	var names_by_point: Dictionary = {}
	for index in range(_calibration_list.item_count):
		var row: Dictionary = _calibration_list.get_item_metadata(index)
		var marked: bool = _positions.has(row["id"])
		var prefix: String = "✓ " if marked else "○ "
		var suffix: String = " · 有拜访" if row.get("has_visits", false) else ""
		_calibration_list.set_item_text(index, prefix + str(row["name"]) + suffix)
		if marked:
			var xy: Array = _positions[row["id"]]
			var point := Vector2(xy[0], xy[1])
			if not names_by_point.has(point):
				names_by_point[point] = PackedStringArray()
			var names: PackedStringArray = names_by_point[point]
			names.append(str(row["name"]))
			names_by_point[point] = names
	if _canvas != null:
		_canvas.clear_pins()
		for point in names_by_point:
			_canvas.add_pin(point, MapCanvas.make_marker("、".join(names_by_point[point]), []))
	_refresh_calibration()


func _refresh_calibration() -> void:
	var marked_selection: bool = false
	for index in _calibration_list.get_selected_items():
		marked_selection = marked_selection or _positions.has(_calibration_list.get_item_metadata(index)["id"])
	_clear_marks.disabled = _busy or not marked_selection
	if _canvas != null:
		_canvas.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND if not _calibration.visible else (
			Control.CURSOR_CROSS if _calibration_list.is_anything_selected() else Control.CURSOR_ARROW
		)


func refresh_theme() -> void:
	if _columns == null:
		return
	_columns.add_theme_constant_override("separation", UITheme.space(3))
	for side in ["left", "top", "right", "bottom"]:
		_settings_inset.add_theme_constant_override("margin_" + side, UITheme.space(1))
	_style.custom_minimum_size.y = UITheme.px(85)
	_geography.custom_minimum_size.y = UITheme.px(102)
	_calibration_list.custom_minimum_size.y = UITheme.px(240)
	_apply.custom_minimum_size.y = UITheme.px(44)
	for input in [_style, _geography, _count, _candidate_picker, _area_picker, _search, _pending]:
		UIInputStyle.apply(input)
	if _reference != null:
		UIInputStyle.apply(_reference._options)
	for check: CheckBox in _location_checks.values():
		_style_location_check(check)
	_fit_workspace()


func _style_location_check(check: CheckBox) -> void:
	check.custom_minimum_size.y = UITheme.px(40)
	UIInputStyle.apply(check)
	# UITheme renders icons at twice the requested size for high-density displays.
	var side: int = UITheme.px(10)
	check.add_theme_icon_override("checked", UITheme.icon("check-circle", UITheme.col("accent"), side))
	check.add_theme_icon_override("unchecked", UITheme.icon("circle", UITheme.col("text_muted"), side))
	check.add_theme_constant_override("h_separation", UITheme.space(2))
	check.add_theme_stylebox_override("focus", UITheme.style("focus"))


func _fit_workspace() -> void:
	# At narrow widths the panels share the page scroll instead of shrinking their controls.
	var stacked: bool = _layout_scroll.size.x < UITheme.px(795)
	_columns.vertical = stacked
	_left_panel.custom_minimum_size.x = 0 if stacked else UITheme.px(355)
	_settings_scroll.vertical_scroll_mode = (
		ScrollContainer.SCROLL_MODE_DISABLED if stacked else ScrollContainer.SCROLL_MODE_RESERVE
	)
	_preview.custom_minimum_size.y = UITheme.px(104 if stacked else 132)
	_right_panel.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_right_panel.custom_minimum_size.y = (
		clampf(_layout_scroll.size.y, UITheme.px(254), UITheme.px(382)) if stacked else 0
	)


func _fit_map_preview() -> void:
	if _canvas == null:
		return
	_canvas.fit(_preview.size)
	_canvas.size = _canvas.custom_minimum_size
	_canvas.position = (_preview.size - _canvas.size) * 0.5


func set_status(message: String, busy: bool = false) -> void:
	_busy = busy
	_status.text = message
	_refresh_controls()


func _refresh_controls() -> void:
	var selected: int = 0
	var shown := 0
	var checked := 0
	for check: CheckBox in _location_checks.values():
		check.disabled = _busy
		selected += int(check.button_pressed)
		if check.visible:
			shown += 1
			checked += int(check.button_pressed)
	_selected_count.text = "地图地点 · %d / %d" % [selected, _location_checks.size()]
	if shown < _location_checks.size():
		_selected_count.text += "  ·  筛选 %d" % shown
	_select_all.disabled = _busy or checked == shown
	_select_none.disabled = _busy or checked == 0
	_invert.disabled = _busy or shown == 0
	_recommend.disabled = _invert.disabled
	_organize.disabled = _busy or not _organization.has("revision") or _calibration.visible
	_generate.disabled = _busy or selected == 0
	_apply.disabled = _busy or (_artwork == null and _area_picker.item_count <= 1 and not _organization.has("revision"))
	_area_picker.disabled = _busy or _area_picker.item_count <= 1
	_add_area.disabled = _busy or not _loaded
	_zoom.disabled = _busy or _artwork == null
	_calibration_btn.disabled = _busy or _artwork == null or _locations.is_empty()
	_candidate_picker.disabled = _busy or _candidate_picker.item_count <= 1
	_style.editable = not _busy
	_geography.editable = not _busy
	if _reference != null:
		_reference.set_enabled(not _busy)
	_refresh_calibration()
