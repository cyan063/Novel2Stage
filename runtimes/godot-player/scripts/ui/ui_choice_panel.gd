class_name UIChoicePanel
extends Control
## 抉择选项面板：按 `choice_layout` 渲染为 list（竖排）/ cards（横向卡片）/ bookmarks（书签）。
## 选项为 {text, lineage("canon"|"derived"), allowed, hint}；点击或按数字键触发 `chosen(index)`。

signal chosen(index: int)

var _backdrop: ColorRect
var _center: CenterContainer
var _box: VBoxContainer
var _prompt: Label
var _prompt_rule: ColorRect
var _holder: Container
var _custom_view: Control
var _buttons: Array[Button] = []
var _options: Array = []
var _prompt_text: String = ""


func _init() -> void:
	visible = false
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	mouse_filter = Control.MOUSE_FILTER_STOP
	add_to_group(UITheme.GROUP)
	_backdrop = ColorRect.new()
	_backdrop.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_backdrop.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(_backdrop)
	_center = CenterContainer.new()
	_center.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_center.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(_center)
	_box = VBoxContainer.new()
	_box.add_theme_constant_override("separation", UITheme.space(5))
	_box.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_center.add_child(_box)
	_prompt = Label.new()
	_prompt.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_prompt.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_prompt.custom_minimum_size = Vector2(560, 0)
	_prompt.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_box.add_child(_prompt)
	_prompt_rule = ColorRect.new()
	_prompt_rule.custom_minimum_size = Vector2(120, 2)
	_prompt_rule.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
	_prompt_rule.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_box.add_child(_prompt_rule)
	refresh_theme()


func clear_options() -> void:
	_buttons.clear()
	_options.clear()
	_remove_custom_view()
	if _holder != null and is_instance_valid(_holder):
		_box.remove_child(_holder)
		_holder.queue_free()
	_holder = null


func set_prompt(text: String) -> void:
	_prompt_text = text
	_prompt.text = text if text != "" else "抉择时刻"


func set_options(options: Array, custom_view: Control = null, fullscreen: bool = false) -> void:
	clear_options()
	_options = options.duplicate()
	if custom_view != null:
		_custom_view = custom_view
		if fullscreen:
			_center.hide()
			add_child(custom_view)
			custom_view.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
		else:
			_box.add_child(custom_view)
		return
	_build_options()


func clear_custom_view() -> void:
	if _custom_view == null:
		return
	_remove_custom_view()
	_build_options()
	if visible:
		open()


func _remove_custom_view() -> void:
	if is_instance_valid(_custom_view):
		_custom_view.get_parent().remove_child(_custom_view)
		_custom_view.queue_free()
	_custom_view = null
	_center.show()


func _build_options() -> void:
	var options: Array = _options
	var mode: String = str(UITheme.lay("choice_layout"))
	if mode == "cards" and options.size() <= 4:
		var row: HBoxContainer = HBoxContainer.new()
		row.add_theme_constant_override("separation", UITheme.space(4))
		row.alignment = BoxContainer.ALIGNMENT_CENTER
		_holder = row
	else:
		var col_box: VBoxContainer = VBoxContainer.new()
		col_box.add_theme_constant_override("separation", UITheme.space(3))
		col_box.custom_minimum_size = Vector2(UITheme.px(760), 0)
		_holder = col_box
	_holder.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_box.add_child(_holder)
	for i in range(options.size()):
		_holder.add_child(_make_button(i, options[i], mode))
	refresh_theme()


func _make_button(index: int, opt: Dictionary, mode: String) -> Button:
	var allowed: bool = bool(opt.get("allowed", true))
	var lineage: String = str(opt.get("lineage", "canon"))
	var btn: Button = Button.new()
	btn.disabled = not allowed
	btn.focus_mode = Control.FOCUS_ALL
	btn.alignment = HORIZONTAL_ALIGNMENT_LEFT
	btn.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND if allowed else Control.CURSOR_FORBIDDEN
	btn.set_meta("lineage", lineage)
	btn.set_meta("mode", mode)
	btn.set_meta("index", index)
	var num_prefix: String = "%d  ·  " % (index + 1)
	var hint: String = str(opt.get("hint", ""))
	var body: String = str(opt.get("text", ""))
	if not allowed and hint != "":
		body += "\n" + hint
	btn.text = num_prefix + body
	if mode == "cards" and _options.size() <= 4:
		btn.custom_minimum_size = Vector2(UITheme.px(340), UITheme.px(150))
		btn.alignment = HORIZONTAL_ALIGNMENT_CENTER
	else:
		btn.custom_minimum_size = Vector2(0, UITheme.px(64))
		btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	btn.pressed.connect(func() -> void:
		chosen.emit(index)
	)
	btn.mouse_entered.connect(func() -> void:
		if allowed:
			UITheme.play_sfx("ui_hover")
	)
	return btn


func buttons() -> Array[Button]:
	var out: Array[Button] = []
	if _holder == null:
		return out
	for ch in _holder.get_children():
		if ch is Button:
			out.append(ch)
	return out


func open() -> void:
	visible = true
	var btns: Array[Button] = buttons()
	var d: float = UITheme.dur("normal")
	for i in range(btns.size()):
		var b: Button = btns[i]
		if d <= 0.0:
			continue
		b.modulate.a = 0.0
		var tw: Tween = create_tween().set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
		tw.tween_interval(0.05 * i)
		tw.tween_property(b, "modulate:a", 1.0, d)
	for b in btns:
		if not b.disabled:
			b.grab_focus()
			break


func close() -> void:
	visible = false


func _unhandled_key_input(event: InputEvent) -> void:
	if not visible or _custom_view != null or not (event is InputEventKey) or not event.pressed or event.echo:
		return
	var idx: int = int(event.keycode) - int(KEY_1)
	if idx >= 0 and idx < _options.size() and bool(_options[idx].get("allowed", true)):
		get_viewport().set_input_as_handled()
		UITheme.play_sfx("ui_click")
		chosen.emit(idx)


func refresh_theme() -> void:
	if _prompt == null:
		return
	_backdrop.color = UITheme.col("overlay")
	_prompt.add_theme_font_override("font", UITheme.font("title", true))
	_prompt.add_theme_font_size_override("font_size", UITheme.fsize("font_size_base") + 6)
	_prompt.add_theme_color_override("font_color", UITheme.col("bg_primary") if UITheme.is_light else UITheme.col("accent"))
	_prompt_rule.color = UITheme.col("accent", 0.7)
	for b in buttons():
		_style_button(b)


func _style_button(btn: Button) -> void:
	var lineage: String = str(btn.get_meta("lineage", "canon"))
	var variant: String = "derived" if lineage == "derived" else "canon"
	var sel: String = "choice." + variant
	var mode: String = str(btn.get_meta("mode", "list"))
	var extra: Dictionary = {}
	if mode == "cards":
		extra = {"pad_h": float(UITheme.space(6)), "pad_v": float(UITheme.space(5)),
			"radius": minf(float(UITheme.radius()) + 4.0, 22.0)}
	btn.add_theme_stylebox_override("normal", UITheme.style_with(sel, extra))
	btn.add_theme_stylebox_override("hover", UITheme.style_with(sel + ":hover", extra))
	btn.add_theme_stylebox_override("pressed", UITheme.style_with(sel + ":pressed", extra))
	btn.add_theme_stylebox_override("disabled", UITheme.style_with(sel + ":disabled", extra))
	btn.add_theme_stylebox_override("focus", UITheme.style("focus"))
	var normal_col := UITheme.text_color(sel)
	var pressed_col := UITheme.text_color(sel + ":pressed")
	btn.add_theme_color_override("font_color", normal_col)
	btn.add_theme_color_override("font_focus_color", normal_col)
	btn.add_theme_color_override("font_hover_color", UITheme.text_color(sel + ":hover"))
	btn.add_theme_color_override("font_pressed_color", pressed_col)
	btn.add_theme_color_override("font_hover_pressed_color", pressed_col)
	btn.add_theme_color_override("font_disabled_color", UITheme.text_color(sel + ":disabled"))
	btn.add_theme_font_override("font", UITheme.font("body"))
	btn.add_theme_font_size_override("font_size", UITheme.fsize("font_size_choice"))
