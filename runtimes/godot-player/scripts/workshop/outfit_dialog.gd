extends UIModal

signal submitted(change: Dictionary)
signal preview_requested(variant: String, target: TextureRect)

var selected := "default"
var edited := false
var saved := false
var _anchor := ""
var _character: Dictionary
var _names := {}
var _cards := HBoxContainer.new()
var _actions := HFlowContainer.new()
var _scope := OptionButton.new()
var _scene := OptionButton.new()
var _checks := VBoxContainer.new()
var _status := UITheme.label("", "text_muted", "font_size_hud")
var _apply: UIButton
var _edit: UIButton
var _saving := false


func _init(variant: String, anchor: String) -> void:
	super._init("管理造型与场景", "正在读取角色和出场场景…", "image", Vector2(860, 610), true)
	body.add_theme_constant_override("separation", UITheme.space(2))
	selected = variant
	_anchor = anchor
	var strip := ScrollContainer.new()
	strip.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	strip.follow_focus = true
	strip.size_flags_vertical = Control.SIZE_EXPAND_FILL
	strip.custom_minimum_size.y = UITheme.px(108)
	strip.custom_maximum_size.y = UITheme.px(200)
	_cards.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_cards.add_theme_constant_override("separation", UITheme.space(2))
	strip.add_child(_cards)
	body.add_child(strip)
	_actions.add_theme_constant_override("h_separation", UITheme.space(2))
	_actions.add_theme_constant_override("v_separation", UITheme.space(2))
	body.add_child(_actions)
	body.add_child(HSeparator.new())
	var line := HBoxContainer.new()
	line.add_theme_constant_override("separation", UITheme.space(2))
	UIInputStyle.apply(_scope)
	UIInputStyle.apply(_scene)
	line.add_child(UITheme.label("应用范围", "text_primary", "font_size_base", true))
	for title in ["仅本场", "从本场延续到下次换装", "自选多场"]:
		_scope.add_item(title)
	_scope.item_selected.connect(_range_changed)
	line.add_child(_scope)
	_scene.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_scene.fit_to_longest_item = false
	_scene.clip_text = true
	_scene.item_selected.connect(func(i: int) -> void: _anchor = _scene.get_item_metadata(i))
	line.add_child(_scene)
	body.add_child(line)
	var list := ScrollContainer.new()
	list.custom_minimum_size.y = UITheme.px(86)
	list.size_flags_vertical = Control.SIZE_EXPAND_FILL
	list.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	_checks.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	list.add_child(_checks)
	list.hide()
	body.add_child(list)
	_status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	body.add_child(_status)
	_edit = add_footer_button("编辑定妆照", "secondary", "image")
	_edit.pressed.connect(func() -> void:
		edited = true
		close()
	)
	_apply = add_footer_button("应用造型", "primary")
	_apply.pressed.connect(_assign)
	set_busy(true, "")


func set_busy(busy: bool, message: String) -> void:
	_saving = busy
	body.mouse_behavior_recursive = Control.MOUSE_BEHAVIOR_DISABLED if busy else Control.MOUSE_BEHAVIOR_INHERITED
	body.focus_behavior_recursive = Control.FOCUS_BEHAVIOR_DISABLED if busy else Control.FOCUS_BEHAVIOR_INHERITED
	_edit.disabled = busy or _character.is_empty()
	_apply.disabled = _edit.disabled or _scene.item_count == 0
	_status.text = message


func populate(character: Dictionary, variant: String = "") -> void:
	_character = character
	set_title(str(character.name) + " · 管理造型与场景", "选中造型后可编辑定妆照，或将它应用到指定场景。重新生成时保留手动选择。")
	if variant != "":
		selected = variant
	for group in [_cards, _checks]:
		_clear(group)
	_names.clear()
	_scene.clear()
	var cards := ButtonGroup.new()
	for slot in character.variants:
		_names[slot.id] = slot.label
		_add_card(slot, cards)
	if not _names.has(selected):
		selected = "default"
	for row in character.scenes:
		var title := "%03d · %s   /   %s%s" % [row.index, row.title, _names.get(row.variant, row.variant), " · 手动" if row.manual else ""]
		_scene.add_item(title)
		var i := _scene.item_count - 1
		_scene.set_item_metadata(i, row.anchor)
		var check := CheckBox.new()
		check.text = title
		check.clip_text = true
		check.tooltip_text = title
		check.set_meta("anchor", row.anchor)
		UIInputStyle.apply(check)
		_checks.add_child(check)
		if row.anchor == _anchor:
			_scene.select(i)
			check.button_pressed = true
	_scope.disabled = _scene.item_count == 0
	_scene.disabled = _scope.disabled
	_select(selected)
	set_busy(false, "")
	_range_changed(_scope.selected)


func _add_card(slot: Dictionary, group: ButtonGroup) -> void:
	var card := UIButton.new()
	card.toggle_mode = true
	card.button_group = group
	card.custom_minimum_size.x = maxi(UITheme.px(148), UITheme.fsize("font_size_hud") * 10)
	card.tooltip_text = str(slot.label) + "\n" + str(slot.prompt)
	card.accessibility_name = str(slot.label)
	card.set_meta("id", slot.id)
	card.pressed.connect(_select.bind(slot.id))
	_cards.add_child(card)
	var active := UITheme.style_with("button.secondary:pressed", {
		"border": UITheme.col("accent"), "border_width": 2.0, "bg": UITheme.col("accent", 0.16),
	})
	card.add_theme_stylebox_override("pressed", active)
	card.add_theme_stylebox_override("hover_pressed", active)
	var col := VBoxContainer.new()
	col.mouse_behavior_recursive = Control.MOUSE_BEHAVIOR_DISABLED
	card.add_child(col)
	col.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT, Control.PRESET_MODE_MINSIZE, UITheme.px(6))
	var image := TextureRect.new()
	image.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	image.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	image.size_flags_vertical = Control.SIZE_EXPAND_FILL
	col.add_child(image)
	var state := "待生成"
	for cell in slot.full_grid:
		if cell.expression != "neutral":
			continue
		if cell.get("fallback_variant"):
			state = "借用其他造型"
		elif cell.has_image and (cell.has_local or cell.state not in ["placeholder", "missing"]):
			state = "待应用" if cell.get("pending") else "已有定妆照"
			preview_requested.emit(slot.id, image)
		break
	if state in ["待生成", "借用其他造型"]:
		image.stretch_mode = TextureRect.STRETCH_KEEP_CENTERED
		image.texture = UITheme.icon("image", UITheme.col("text_muted", 0.55), UITheme.px(20))
	for line in [str(slot.label), "%s · %d 场" % [state, slot.scene_count]]:
		var label := UITheme.label(line, "text_primary" if line == slot.label else "text_muted", "font_size_hud", line == slot.label)
		label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		label.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
		col.add_child(label)


func _clear(group: Container) -> void:
	for child in group.get_children():
		group.remove_child(child)
		child.queue_free()


func _select(vid: String) -> void:
	selected = vid
	for card in _cards.get_children():
		if card.get_meta("id") == vid:
			card.button_pressed = true
			_cards.get_parent().call_deferred("ensure_control_visible", card)
	_clear(_actions)
	_action("新增造型", _name_form.bind(true))
	_action("重命名", _name_form.bind(false))
	if vid != "default":
		_action("删除", _delete_form)
	var title := str(_names[vid])
	_apply.text = "应用「%s」" % (title.left(10) + "…" if title.length() > 10 else title)
	_apply.tooltip_text = "应用「%s」" % title


func _action(title: String, callback: Callable) -> void:
	var button := UIButton.new(title, "secondary")
	button.pressed.connect(callback)
	_actions.add_child(button)


func _name_form(create: bool) -> void:
	_clear(_actions)
	var field := UIField.line("造型名称，如冬季校服")
	field.max_length = 30
	field.custom_minimum_size.x = UITheme.px(250)
	field.text = "" if create else _names[selected]
	UIInputStyle.apply(field)
	_actions.add_child(field)
	var confirm := func() -> void:
		_submit({"op": "create" if create else "rename", "label": field.text})
	field.text_submitted.connect(func(_value: String) -> void: confirm.call())
	_action("创建" if create else "保存", confirm)
	_action("取消", _select.bind(selected))
	field.grab_focus()
	field.select_all()


func _delete_form() -> void:
	_clear(_actions)
	_actions.add_child(UITheme.label("删除后，引用场景改用", "text_primary", "font_size_hud"))
	var picker := OptionButton.new()
	UIInputStyle.apply(picker)
	picker.fit_to_longest_item = false
	picker.clip_text = true
	picker.custom_minimum_size.x = UITheme.px(210)
	picker.add_item("请选择替代造型")
	for vid in _names:
		if vid != selected:
			picker.add_item(_names[vid])
			picker.set_item_metadata(picker.item_count - 1, vid)
	_actions.add_child(picker)
	_action("确认删除", func() -> void:
		_submit({"op": "delete", "replacement": picker.get_selected_metadata()})
	)
	_action("取消", _select.bind(selected))


func _range_changed(mode: int) -> void:
	_scene.visible = mode != 2
	_checks.get_parent().visible = mode == 2
	_status.text = ["只修改选中的出场场景。", "沿用至该角色下次换装、手动指定或切换时间线前。", "勾选需要统一换装的场景。"][mode]
	if _scope.disabled:
		_status.text = "暂无出场场景，可先编辑定妆照。"


func _assign() -> void:
	var anchors := []
	if _scope.selected == 2:
		for check in _checks.get_children():
			if check.button_pressed:
				anchors.append(check.get_meta("anchor"))
	else:
		anchors.append(_scene.get_selected_metadata())
	if anchors.is_empty():
		_status.text = "请先选择场景。"
		return
	_submit({"op": "assign", "anchors": anchors, "follow": _scope.selected == 1})


func _submit(change: Dictionary) -> void:
	if _saving:
		return
	change.variant = selected
	set_busy(true, "正在保存…")
	submitted.emit(change)
