extends ScrollContainer
## 预设一次性配置作品，之后各项可以独立调整。

signal save_requested(changes: Dictionary)
signal preset_applied(id: String)
signal library_requested
signal extensions_requested

const STAGE_CN := {"s3_scenes": "场景切分", "s4_annotate": "标注", "s6_direction": "演出"}
const AUTO_GENRE := "自动匹配全部题材"

var _columns := BoxContainer.new()
var _preset := OptionButton.new()
var _style := OptionButton.new()
var _genre := OptionButton.new()
var _visual := UIField.line("例如水墨淡彩，留空使用默认画风")
var _music := UIField.line("自动匹配，也可填写古风、钢琴等标签")
var _apply := UIButton.new("应用预设", "primary", "layers")
var _save := UIButton.new("保存调整", "primary", "check")
var _libraries := UIButton.new("选择素材库", "secondary", "library")
var _extensions := UIButton.new("选择特效扩展", "secondary", "sparkles")
var _summary: Label
var _guide: Label
var _sources: Label
var _status: Label
var _active: Dictionary = {}
var _names: Dictionary = {}
var _busy := false


func _init() -> void:
	follow_focus = true
	horizontal_scroll_mode = SCROLL_MODE_DISABLED
	var body := VBoxContainer.new()
	body.size_flags_horizontal = SIZE_EXPAND_FILL
	body.add_theme_constant_override("separation", UITheme.space(3))
	add_child(body)
	_status = _note(body)
	_columns.add_theme_constant_override("separation", UITheme.space(3))
	body.add_child(_columns)
	resized.connect(func() -> void: _columns.vertical = size.x < UITheme.px(860))
	var left := VBoxContainer.new()
	left.size_flags_horizontal = SIZE_EXPAND_FILL
	left.add_theme_constant_override("separation", UITheme.space(3))
	_columns.add_child(left)
	var presets := _card(left, "题材预设")
	presets.add_child(UIField.new("", _preset))
	_summary = _note(presets)
	presets.add_child(_apply)
	_preset.item_selected.connect(_preview_preset)
	_apply.pressed.connect(func() -> void:
		var id: String = _preset.get_selected_metadata().id
		if id.is_empty():
			save_requested.emit({"preset": ""})
		else:
			preset_applied.emit(id)
	)

	var sources := _card(left, "素材来源")
	_sources = _note(sources)
	var actions := HFlowContainer.new()
	actions.add_theme_constant_override("h_separation", UITheme.space(2))
	sources.add_child(actions)
	actions.add_child(_libraries)
	actions.add_child(_extensions)
	_libraries.pressed.connect(library_requested.emit)
	_extensions.pressed.connect(extensions_requested.emit)

	var options := _card(_columns, "单项调整")
	options.add_child(UIField.new("改编风格", _style))
	_guide = _note(options)
	options.add_child(UIField.new("美术风格", _visual, "用于匹配立绘和背景，也用于生成画面。例如古风、水墨。"))
	options.add_child(UIField.new("配乐偏好", _music, "多个标签用顿号分隔，留空时自动匹配。"))
	options.add_child(UIField.new("特效题材", _genre, "下次自动编排时生效，通用特效始终可用。"))
	options.add_child(_save)
	_visual.max_length = 1200
	_music.max_length = 120
	for picker in [_style, _preset, _genre]:
		picker.fit_to_longest_item = false
		picker.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_preset.accessibility_name = "题材预设"
	_style.item_selected.connect(_preview_style)
	_genre.item_selected.connect(_update_actions.unbind(1))
	_visual.text_changed.connect(_update_actions.unbind(1))
	_music.text_changed.connect(_update_actions.unbind(1))
	_save.pressed.connect(func() -> void: save_requested.emit(_changes()))
	show_message("正在读取作品方案…")


func _card(parent: Control, title: String) -> VBoxContainer:
	var panel := UIPanel.new("card", {"pad_h": UITheme.space(4), "pad_v": UITheme.space(3)})
	panel.size_flags_horizontal = SIZE_EXPAND_FILL
	panel.size_flags_vertical = SIZE_SHRINK_BEGIN
	parent.add_child(panel)
	var col := VBoxContainer.new()
	col.add_theme_constant_override("separation", UITheme.space(2))
	panel.add_child(col)
	col.add_child(UITheme.label(title, "text_primary", "font_size_base", true, "title"))
	return col


func _note(parent: Control) -> Label:
	var label := UITheme.label("", "text_muted", "font_size_hud")
	label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	parent.add_child(label)
	return label


func show_message(message: String, tone := "text_muted") -> void:
	_columns.hide()
	_status.text = message
	_status.add_theme_color_override("font_color", UITheme.col(tone))


func set_plan(data: Dictionary) -> void:
	_active = data.active
	_names = {"libraries": data.get("library_names", {}), "fx": {}, "style": {}}
	for kind in ["style", "fx"]:
		for row in data.get(kind, []):
			_names[kind][row.id] = row.name
	_fill(_preset, data.preset, _active.preset, "自定义")
	_fill(_style, data.style, _active.style, "默认改编风格")
	_genre.clear()
	_genre.add_item(AUTO_GENRE)
	_genre.set_item_metadata(0, "")
	for group in data.fx_genres:
		_genre.add_item(group)
		_genre.set_item_metadata(_genre.item_count - 1, group)
		if group == _active.fx_genre:
			_genre.select(_genre.item_count - 1)
	if _active.fx_genre != "" and _genre.selected == 0:
		_genre.add_item("旧版题材 · " + _active.fx_genre)
		_genre.set_item_metadata(_genre.item_count - 1, _active.fx_genre)
		_genre.select(_genre.item_count - 1)
	_visual.text = _active.visual_style
	_music.text = _active.music_preference
	_sources.text = "素材库　%s\n特效扩展　%s" % [
		_labels("libraries", _active.libraries, "未选用外部库"), _labels("fx", _active.fx, "仅使用内置特效")]
	_preview_style(_style.selected)
	_preview_preset(_preset.selected)
	_columns.show()
	set_busy(false)


func _fill(picker: OptionButton, rows: Array, current: String, default_name: String) -> void:
	picker.clear()
	picker.add_item(default_name)
	picker.set_item_metadata(0, {"id": "", "valid": true})
	for row in rows:
		picker.add_item(row.name if row.valid else "%s（未通过校验）" % row.name)
		picker.set_item_metadata(picker.item_count - 1, row)
		if row.id == current:
			picker.select(picker.item_count - 1)
	if not current.is_empty() and picker.selected == 0:
		picker.add_item("未安装 · " + current)
		picker.set_item_metadata(picker.item_count - 1, {"id": current, "valid": false})
		picker.select(picker.item_count - 1)


func _labels(kind: String, ids: Array, fallback := "") -> String:
	var names := PackedStringArray()
	for id in ids:
		names.append(_names[kind].get(id, "%s（不可用）" % id))
	return fallback if names.is_empty() else "、".join(names)


func _preview_preset(index: int) -> void:
	var row: Dictionary = _preset.get_item_metadata(index)
	var lines := PackedStringArray()
	if row.id == "":
		lines.append("选择一个预设可先查看改动。切换为自定义会保留各项设置。")
	else:
		if row.get("description", "") != "":
			lines.append(row.description)
		var settings: Dictionary = row.get("settings", {})
		if settings.has("style"):
			lines.append("改编风格　" + _labels("style", [settings.style]))
		if settings.has("libraries"):
			lines.append("素材库　" + _labels("libraries", settings.libraries))
		if settings.has("fx"):
			lines.append("特效扩展　" + _labels("fx", settings.fx))
		if settings.has("visual_style"):
			lines.append("美术风格　" + (settings.visual_style if settings.visual_style else "默认画风"))
		if settings.has("music_preference"):
			lines.append("配乐偏好　" + (settings.music_preference if settings.music_preference else "自动匹配"))
		if settings.has("fx_genre"):
			lines.append("特效题材　" + (settings.fx_genre if settings.fx_genre else AUTO_GENRE))
		lines.append("只替换列出的设置，其他选择保留。")
	_summary.text = "\n".join(lines + PackedStringArray(row.get("errors", []) + row.get("warnings", [])))
	_update_actions()


func _preview_style(index: int) -> void:
	var row: Dictionary = _style.get_item_metadata(index)
	var lines := PackedStringArray(row.get("errors", []) + row.get("warnings", []))
	for stage in row.get("stages", []):
		var label: String = STAGE_CN.get(stage, stage)
		lines.append(label + "　" + str(row.preview.get(stage, "")).trim_prefix(label))
	_guide.text = "\n".join(lines) if not lines.is_empty() else "影响场景切分、标注和演出，保留小说原文。"
	_update_actions()


func _changes() -> Dictionary:
	var values := {"style": _style.get_selected_metadata().id, "visual_style": _visual.text.strip_edges(),
		"music_preference": _music.text.strip_edges(), "fx_genre": _genre.get_selected_metadata()}
	for key in values.keys():
		if values[key] == _active[key]:
			values.erase(key)
	return values


func set_busy(busy: bool) -> void:
	_busy = busy
	for picker in [_preset, _style, _genre]:
		picker.disabled = busy
	_visual.editable = not busy
	_music.editable = not busy
	_update_actions()


func _update_actions() -> void:
	var preset: Dictionary = _preset.get_selected_metadata()
	var changes := _changes()
	var dirty := not changes.is_empty()
	_save.disabled = _busy or not dirty or (changes.has("style") and not _style.get_selected_metadata().valid)
	_apply.disabled = _busy or dirty or not preset.valid or (preset.id == "" and _active.preset == "")
	_apply.text = "切换为自定义" if preset.id == "" else ("重新应用预设" if preset.id == _active.preset else "应用预设")
	_libraries.disabled = _busy or dirty
	_extensions.disabled = _busy or dirty
	if _busy:
		_status.text = "正在保存…"
	elif dirty:
		_status.text = "单项调整尚未保存，请先保存再切换方案或素材来源。"
	elif preset.id != _active.preset:
		_status.text = "正在预览，尚未应用。单项调整显示的是当前作品的设置。"
	else:
		_status.text = "方案只用于当前作品。更改后，已生成的内容保持不变。"
	_status.add_theme_color_override("font_color", UITheme.col("warning" if dirty else "text_muted"))


func show_result(res: Dictionary) -> void:
	if int(res.get("_status", 0)) != 200:
		_status.text = "保存失败：" + str(res.get("error", "请重试"))
		_status.add_theme_color_override("font_color", UITheme.col("danger"))
		return
	var skipped: Array = res.get("skipped", [])
	_status.text = "已保存到本作品。" if skipped.is_empty() else "已应用可用设置，已跳过缺失项：" + "、".join(skipped)
	_status.add_theme_color_override("font_color", UITheme.col("success" if skipped.is_empty() else "warning"))
