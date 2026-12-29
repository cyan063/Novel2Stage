class_name UISegmented
extends HBoxContainer
## 分段单选：替代默认下拉与自绘分段按钮。选项为 [{id, label, icon?}] 或字符串数组。

signal selected(id: String, index: int)

var _buttons: Array[Button] = []
var _ids: Array[String] = []
var current_index: int = -1


func _init(options: Array = [], initial: int = 0) -> void:
	add_theme_constant_override("separation", UITheme.space(1))
	add_to_group(UITheme.GROUP)
	set_options(options, initial)


func set_options(options: Array, initial: int = 0) -> void:
	for child in get_children():
		child.queue_free()
	_buttons.clear()
	_ids.clear()
	for i in range(options.size()):
		var opt: Variant = options[i]
		var opt_id: String = str(opt.get("id", i)) if typeof(opt) == TYPE_DICTIONARY else str(opt)
		var opt_label: String = str(opt.get("label", opt_id)) if typeof(opt) == TYPE_DICTIONARY else str(opt)
		var opt_icon: String = str(opt.get("icon", "")) if typeof(opt) == TYPE_DICTIONARY else ""
		var btn: Button = Button.new()
		btn.text = opt_label
		btn.toggle_mode = true
		btn.focus_mode = Control.FOCUS_ALL
		btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		btn.set_meta("icon_name", opt_icon)
		var idx: int = i
		btn.pressed.connect(func() -> void: select(idx, true))
		btn.mouse_entered.connect(func() -> void: UITheme.play_sfx("ui_hover"))
		add_child(btn)
		_buttons.append(btn)
		_ids.append(opt_id)
	current_index = -1
	if not options.is_empty():
		select(clampi(initial, 0, options.size() - 1), false)
	else:
		_apply_style()


func select(index: int, emit: bool = false) -> void:
	if index < 0 or index >= _buttons.size():
		return
	current_index = index
	for i in range(_buttons.size()):
		_buttons[i].set_pressed_no_signal(i == index)
	_apply_style()
	if emit:
		selected.emit(_ids[index], index)


func current_id() -> String:
	return _ids[current_index] if current_index >= 0 and current_index < _ids.size() else ""


func refresh_theme() -> void:
	_apply_style()


func _apply_style() -> void:
	for i in range(_buttons.size()):
		var btn: Button = _buttons[i]
		var is_sel: bool = i == current_index
		var state: String = "selected" if is_sel else ""
		var sel: String = "segment" + (":" + state if state != "" else "")
		btn.add_theme_stylebox_override("normal", UITheme.style(sel))
		btn.add_theme_stylebox_override("hover", UITheme.style("segment:selected" if is_sel else "segment:hover"))
		btn.add_theme_stylebox_override("pressed", UITheme.style("segment:selected"))
		btn.add_theme_stylebox_override("focus", UITheme.style("focus"))
		var c: Color = UITheme.text_color(sel) if is_sel else UITheme.col("text_muted")
		btn.add_theme_color_override("font_color", c)
		btn.add_theme_color_override("font_focus_color", c)
		btn.add_theme_color_override("font_hover_color", UITheme.col("text_primary") if not is_sel else c)
		btn.add_theme_color_override("font_pressed_color", c)
		btn.add_theme_color_override("font_hover_pressed_color", c)
		btn.add_theme_font_override("font", UITheme.font("body", is_sel))
		btn.add_theme_font_size_override("font_size", UITheme.fsize())
		var icon_name: String = str(btn.get_meta("icon_name", ""))
		btn.icon = UITheme.icon(icon_name, c) if icon_name != "" else null
		btn.add_theme_constant_override("icon_max_width", UITheme.px(UITheme.num("icon_size")))
