class_name UIHudDock
extends HFlowContainer
## 舞台功能栏：按 `hud_style` 渲染为 dock（图标 + 文字）、text（纯文字）或 icons（纯图标）。
## 每项为 {id, label, icon, tip, toggle?}；`pressed(id)` 回传点击；toggle 项由外部用 `set_active` 控制高亮。

signal pressed(item_id: String)

var _items: Array[Dictionary] = []
var _buttons: Dictionary = {}
var _active: Dictionary = {}
var _labels: Dictionary = {}
var _compact: bool = false


func _init() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	size_flags_horizontal = Control.SIZE_EXPAND_FILL
	alignment = FlowContainer.ALIGNMENT_END
	resized.connect(_fit_buttons)
	add_to_group(UITheme.GROUP)


func set_items(items: Array) -> void:
	for ch in get_children():
		ch.queue_free()
	_items.clear()
	_buttons.clear()
	for entry in items:
		if typeof(entry) != TYPE_DICTIONARY:
			continue
		_items.append(entry)
		var btn: Button = Button.new()
		btn.focus_mode = Control.FOCUS_NONE
		btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		btn.tooltip_text = str(entry.get("tip", entry.get("label", "")))
		var item_id: String = str(entry.get("id", ""))
		btn.pressed.connect(func() -> void:
			pressed.emit(item_id)
		)
		btn.mouse_entered.connect(func() -> void: UITheme.play_sfx("ui_hover"))
		add_child(btn)
		_buttons[item_id] = btn
	refresh_theme()


func add_extra(item_id: String, label: String, icon_name: String = "puzzle") -> Button:
	var btn: Button = Button.new()
	btn.focus_mode = Control.FOCUS_NONE
	btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	btn.tooltip_text = label
	btn.pressed.connect(func() -> void:
		pressed.emit(item_id)
	)
	btn.mouse_entered.connect(func() -> void: UITheme.play_sfx("ui_hover"))
	add_child(btn)
	_items.append({"id": item_id, "label": label, "icon": icon_name, "tip": label})
	_buttons[item_id] = btn
	refresh_theme()
	return btn


func set_active(item_id: String, on: bool) -> void:
	_active[item_id] = on
	if _buttons.has(item_id):
		var item: Dictionary = {}
		for it in _items:
			if str(it.get("id", "")) == item_id:
				item = it
				break
		_apply_button(_buttons[item_id], item)


func set_label(item_id: String, label: String) -> void:
	_labels[item_id] = label
	if _buttons.has(item_id):
		for it in _items:
			if str(it.get("id", "")) == item_id:
				_apply_button(_buttons[item_id], it)


func refresh_theme() -> void:
	add_theme_constant_override("h_separation", UITheme.space(1))
	add_theme_constant_override("v_separation", UITheme.space(1))
	_compact = _needs_compact_buttons()
	for it in _items:
		var item_id: String = str(it.get("id", ""))
		if _buttons.has(item_id):
			_apply_button(_buttons[item_id], it)


func _fit_buttons() -> void:
	if _compact != _needs_compact_buttons():
		refresh_theme()


func _needs_compact_buttons() -> bool:
	var style_kind: String = str(UITheme.lay("hud_style"))
	if size.x <= 0.0 or style_kind == "icons":
		return false
	var width: float = UITheme.space(1) * maxi(0, _items.size() - 1)
	var font_size: int = UITheme.fsize("font_size_hud")
	for item in _items:
		var id: String = str(item.get("id", ""))
		var label: String = str(_labels.get(id, item.get("label", "")))
		var font: Font = UITheme.font("body", bool(_active.get(id, false)))
		width += ceilf(font.get_string_size(label, HORIZONTAL_ALIGNMENT_LEFT, -1, font_size).x)
		width += UITheme.space(2.5) * 2
		if style_kind != "text" and str(item.get("icon", "")) != "":
			width += UITheme.px(UITheme.num("icon_size") * 0.8) + UITheme.space(1.5)
	return width > size.x


func _apply_button(btn: Button, item: Dictionary) -> void:
	var item_id: String = str(item.get("id", ""))
	var style_kind: String = str(UITheme.lay("hud_style"))
	var on: bool = bool(_active.get(item_id, false))
	var accent: Color = UITheme.col("accent")
	var muted: Color = UITheme.col("text_muted")
	var normal_col: Color = accent if on else muted
	var label: String = str(_labels.get(item_id, item.get("label", "")))
	var icon_name: String = str(item.get("icon", ""))
	btn.accessibility_name = label
	if _compact and icon_name != "":
		style_kind = "icons"

	var base_extra: Dictionary = {"bg": Color(0, 0, 0, 0), "border": Color(0, 0, 0, 0), "border_width": 0.0,
		"radius": float(UITheme.radius()), "pad_h": float(UITheme.space(2.5)), "pad_v": float(UITheme.space(1.4))}
	var hover_extra: Dictionary = base_extra.duplicate()
	hover_extra["bg"] = Color(accent.r, accent.g, accent.b, 0.14)
	var press_extra: Dictionary = base_extra.duplicate()
	press_extra["bg"] = Color(accent.r, accent.g, accent.b, 0.26)
	if on:
		base_extra["bg"] = Color(accent.r, accent.g, accent.b, 0.16)
		base_extra["bw_bottom"] = 2
		base_extra["border"] = accent
	if style_kind == "text":
		base_extra["radius"] = 3.0
		hover_extra["radius"] = 3.0
		press_extra["radius"] = 3.0
		hover_extra["bw_bottom"] = 2
		hover_extra["border"] = accent

	btn.add_theme_stylebox_override("normal", UITheme.style_with("button.ghost", base_extra))
	btn.add_theme_stylebox_override("hover", UITheme.style_with("button.ghost", hover_extra))
	btn.add_theme_stylebox_override("pressed", UITheme.style_with("button.ghost", press_extra))
	btn.add_theme_stylebox_override("focus", StyleBoxEmpty.new())
	btn.add_theme_color_override("font_color", normal_col)
	btn.add_theme_color_override("font_hover_color", UITheme.col("text_primary"))
	btn.add_theme_color_override("font_pressed_color", accent)
	btn.add_theme_font_override("font", UITheme.font("body", on))
	btn.add_theme_font_size_override("font_size", UITheme.fsize("font_size_hud"))
	var side: int = UITheme.px(UITheme.num("icon_size") * 0.8)
	match style_kind:
		"icons":
			btn.text = ""
			btn.icon = UITheme.icon(icon_name, normal_col, side) if icon_name != "" else null
		"text":
			btn.text = label
			btn.icon = null
		_:
			btn.text = label
			btn.icon = UITheme.icon(icon_name, normal_col, side) if icon_name != "" else null
	btn.add_theme_constant_override("icon_max_width", side)
	btn.add_theme_constant_override("h_separation", UITheme.space(1.5))
	btn.icon_alignment = HORIZONTAL_ALIGNMENT_LEFT
