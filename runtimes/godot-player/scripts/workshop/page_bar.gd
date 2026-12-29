extends HFlowContainer
## 作品工坊底部页面栏。按 WorkshopPages 注册表渲染；锁定页不可点击并给出原因；
## 页面角标由服务端数据驱动（如待确认数量）。

signal page_selected(page_id: String)

var _registry: RefCounted
var _current: String = ""
var _buttons: Dictionary = {}


func _init() -> void:
	add_theme_constant_override("h_separation", 0)
	add_theme_constant_override("v_separation", 0)
	add_to_group(UITheme.GROUP)


func bind(registry: RefCounted) -> void:
	_registry = registry
	rebuild()


func rebuild() -> void:
	for child in get_children():
		remove_child(child)
		child.queue_free()
	_buttons.clear()
	if _registry == null:
		return
	for page in _registry.ordered():
		var btn: Button = _make_button(page)
		add_child(btn)
		_buttons[str(page["id"])] = btn
	_apply_selection()


func set_current(page_id: String) -> void:
	_current = page_id
	_apply_selection()


func current() -> String:
	return _current


func _make_button(page: Dictionary) -> Button:
	var btn: Button = Button.new()
	btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	btn.custom_minimum_size = Vector2(0, UITheme.px(44))
	btn.focus_mode = Control.FOCUS_ALL
	btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	btn.set_meta("page_id", str(page["id"]))
	var locked: bool = bool(page.get("locked", false))
	btn.disabled = locked
	btn.tooltip_text = str(page.get("lock_reason", "")) if locked else str(page.get("hint", ""))
	var row: HBoxContainer = HBoxContainer.new()
	row.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	row.alignment = BoxContainer.ALIGNMENT_CENTER
	row.add_theme_constant_override("separation", UITheme.space(2))
	row.mouse_filter = Control.MOUSE_FILTER_IGNORE
	btn.add_child(row)
	var tone: String = "text" if not locked else "muted"
	row.add_child(UIIcon.new(str(page["icon"]), tone, 18))
	var lbl: Label = UITheme.label(str(page["title"]), "text_primary" if not locked else "text_muted", "font_size_base")
	lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
	row.add_child(lbl)
	var badge: int = int(page.get("badge", 0))
	if badge > 0:
		var chip: UIChip = UIChip.new(str(badge) if badge < 100 else "99+", "accent")
		chip.mouse_filter = Control.MOUSE_FILTER_IGNORE
		chip.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		chip.custom_minimum_size = Vector2(0, UITheme.px(20))
		row.add_child(chip)
	# The anchored icon and label do not contribute to Button's minimum size.
	row.minimum_size_changed.connect(_fit_button.bind(btn, row))
	_fit_button(btn, row)
	var page_id: String = str(page["id"])
	btn.pressed.connect(func() -> void:
		page_selected.emit(page_id)
	)
	return btn


func _fit_button(btn: Button, row: HBoxContainer) -> void:
	btn.custom_minimum_size.x = row.get_combined_minimum_size().x + UITheme.space(4)


func _apply_selection() -> void:
	for page_id in _buttons.keys():
		var btn: Button = _buttons[page_id]
		var on: bool = page_id == _current
		var base: Dictionary = {
			"bg": UITheme.col("bg_elevated") if on else Color.TRANSPARENT,
			"border": UITheme.col("accent") if on else Color.TRANSPARENT,
			"border_width": 0.0, "bw_top": 2 if on else 0, "radius": 0.0, "pad_h": 0.0, "pad_v": 0.0,
		}
		var hover: Dictionary = base.duplicate()
		if not on:
			hover["bg"] = UITheme.col("text_primary", 0.06)
		btn.add_theme_stylebox_override("normal", UITheme.style_with("panel.plain", base))
		btn.add_theme_stylebox_override("hover", UITheme.style_with("panel.plain", hover))
		btn.add_theme_stylebox_override("pressed", UITheme.style_with("panel.plain", hover))
		btn.add_theme_stylebox_override("disabled", UITheme.style_with("panel.plain", base))
		btn.add_theme_stylebox_override("focus", UITheme.style("focus"))


func refresh_theme() -> void:
	_apply_selection()
