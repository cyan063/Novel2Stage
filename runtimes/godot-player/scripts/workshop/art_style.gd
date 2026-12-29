extends UIModal

signal save_requested(change: Dictionary)

var picker := OptionButton.new()
var reference
var editor := TextEdit.new()
var status := UITheme.label("", "text_muted", "font_size_hud")
var submit: UIButton
var _saved := ""


func _init(data: Dictionary) -> void:
	super._init("作品画风", "新定妆照、换装、背景和插图共用画风。表情沿用定妆照。", "image", Vector2(690, 645), true)
	_saved = str(data.active.get("visual_style", ""))
	_add_option("当前画风" if _saved else "默认画风", _saved)
	var suggestion := str(data.get("suggested_visual_style", ""))
	if not suggestion.is_empty() and suggestion != _saved:
		_add_option("作品选段推荐", suggestion)
	for preset in data.get("preset", []):
		var style := str(preset.get("settings", {}).get("visual_style", ""))
		if preset.get("valid", false) and not style.is_empty():
			var selected: bool = data.active.get("preset", "") == preset.id
			_add_option(("本作题材 · " if selected else "") + str(preset.name), style)
	if _saved:
		_add_option("恢复默认画风", "")
	picker.fit_to_longest_item = false
	UIInputStyle.apply(picker)
	body.add_child(picker)
	editor.text = _saved
	editor.placeholder_text = "选择题材画风或写下统一的用色、线条、光影和材料。留空使用默认画风。"
	editor.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	editor.custom_minimum_size.y = UITheme.px(138)
	editor.size_flags_vertical = Control.SIZE_EXPAND_FILL
	UIInputStyle.apply(editor)
	body.add_child(editor)
	var current: Dictionary = data.get("style_reference", {})
	var label := "沿用自动参考" if current.is_empty() else "保留 · " + str(current.label)
	reference = preload("res://scripts/workshop/image_reference_picker.gd").new(data.get("style_references", []), label)
	reference._options.set_item_text(1, "移除作品参考图，恢复自动参考")
	reference.automatic_changed.connect(func(_on: bool) -> void: _refresh())
	body.add_child(reference)
	var info := UITheme.label("想统一人物画法，可先选一张满意的定妆照作画风参考。保存后会在作品内保留缩略副本，生成时发送给所选生图服务。新人物参考画法，换装、表情和多人 CG 优先沿用各自的定妆照。", "text_muted", "font_size_hud")
	info.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	body.add_child(info)
	status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	body.add_child(status)
	add_footer_button("取消", "secondary").pressed.connect(close)
	submit = add_footer_button("保存画风", "primary")
	submit.pressed.connect(func() -> void:
		submit.disabled = true
		var change := {"visual_style": editor.text.strip_edges()}
		var choice: Dictionary = reference.selection()
		if not choice.is_empty():
			change["style_reference"] = choice
		save_requested.emit(change)
	)
	picker.item_selected.connect(func(index: int) -> void:
		editor.text = str(picker.get_item_metadata(index))
		_refresh()
	)
	editor.text_changed.connect(_refresh)
	_refresh()


func _add_option(title: String, style: String) -> void:
	picker.add_item(title)
	picker.set_item_metadata(picker.item_count - 1, style)


func _refresh() -> void:
	var value := editor.text.strip_edges()
	submit.disabled = value.length() > 1200 or (value == _saved and reference.selection().is_empty())
	status.text = "%d / 1200 字  ·  保存只更新画风，不发起生成，不替换已有素材或改编设置。" % value.length()


func show_error(message: String) -> void:
	submit.disabled = false
	status.text = message
