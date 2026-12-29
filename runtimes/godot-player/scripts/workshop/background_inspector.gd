extends UIModal
## Location background candidates rendered with the same stage and dialogue as playback.

signal generate_requested(params: Dictionary)
signal preview_requested(candidate_id: String, revision: int)
signal action_requested(action: String, candidate_id: String)
signal style_reference_preview_requested(choice: Dictionary, revision: int, picker: Control)

const StageScript = preload("res://scripts/stage/stage_canvas.gd")
const DialogueScript = preload("res://scripts/ui/ui_dialogue.gd")
const ReferencePicker = preload("res://scripts/workshop/image_reference_picker.gd")

class PreviewTextures extends Node:
	var background: Texture2D
	var portrait: Texture2D

	func load_texture_by_asset_id(_pkg: Dictionary, _id: String) -> Texture2D:
		return background

	func resolve_portrait_texture(_pkg: Dictionary, _cid: String, _expr: String, _var: String) -> Texture2D:
		return portrait

var location: String
var project_id: String
var preview_character: String
var _busy: bool
var _locked: bool
var _pending: bool
var _reference_active: bool
var _has_selected: bool
var _inventory_loaded: bool
var _unit_price: float
var _initial_style: String
var _revision: int
var _choices: OptionButton
var _count: OptionButton
var _mode: OptionButton
var _reference: ReferencePicker
var _cast: VBoxContainer
var _is_cg: bool
var _description: TextEdit
var _style: TextEdit
var _estimate: Label
var _message: Label
var _empty: Label
var _loading: UIProgress
var _frame: TextureRect
var _textures: PreviewTextures
var _stage: StageCanvas
var _dialogue: UIDialogue
var _generate: UIButton
var _adopt: UIButton
var _pin: UIButton
var _delete: UIButton
var _apply: UIButton


func _init(pid: String, loc: String, location_name: String = "") -> void:
	super(location_name if not location_name.is_empty() else loc, "画面候选", "image", Vector2(1480, 820))
	project_id = pid
	location = loc
	_is_cg = location.begins_with("cg.")
	var columns := BoxContainer.new()
	columns.size_flags_vertical = Control.SIZE_EXPAND_FILL
	columns.add_theme_constant_override("separation", UITheme.space(4))
	body.add_child(columns)

	var left := VBoxContainer.new()
	left.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	columns.add_child(left)
	var toolbar := HBoxContainer.new()
	left.add_child(toolbar)
	_choices = OptionButton.new()
	_choices.fit_to_longest_item = false
	_choices.clip_text = true
	_choices.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_choices.add_item("当前 CG" if _is_cg else "当前背景")
	_choices.set_item_metadata(0, "")
	_choices.item_selected.connect(func(_index: int) -> void: _request_preview())
	toolbar.add_child(_choices)
	_mode = OptionButton.new()
	for mode in ["背景底图", "同框 · 白天", "同框 · 夜雨"]:
		_mode.add_item(mode)
	_mode.select(0 if _is_cg else 1)
	_mode.visible = not _is_cg
	_mode.item_selected.connect(func(_index: int) -> void: _render_stage())
	toolbar.add_child(_mode)
	_frame = TextureRect.new()
	_frame.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	_frame.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	_frame.size_flags_vertical = Control.SIZE_EXPAND_FILL
	left.add_child(_frame)
	_empty = UITheme.label("正在读取画面…", "text_muted", "font_size_base")
	_empty.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_empty.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_empty.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	_frame.add_child(_empty)
	_loading = UIProgress.new()
	left.add_child(_loading)
	_set_preview_loading(true)
	_build_stage()

	var settings_scroll := ScrollContainer.new()
	settings_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	settings_scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_RESERVE
	settings_scroll.follow_focus = true
	columns.add_child(settings_scroll)
	var body_bounds: Control = body.get_parent()
	body_bounds.resized.connect(func() -> void:
		var stacked: bool = body_bounds.size.x < UITheme.px(530)
		columns.vertical = stacked
		left.custom_minimum_size.y = UITheme.px(216) if stacked else 0
		settings_scroll.custom_minimum_size.x = 0 if stacked else minf(UITheme.px(390), body_bounds.size.x * 0.48)
		settings_scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED if stacked else ScrollContainer.SCROLL_MODE_RESERVE
	)
	# Keep focus outlines clear of the clipping edge and scrollbar.
	var settings_margin := MarginContainer.new()
	settings_margin.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	for side in ["left", "top", "right", "bottom"]:
		settings_margin.add_theme_constant_override("margin_" + side, UITheme.space(1))
	settings_scroll.add_child(settings_margin)
	var settings := VBoxContainer.new()
	settings.add_theme_constant_override("separation", UITheme.space(2))
	settings_margin.add_child(settings)
	settings.add_child(UITheme.label("CG 画面描述 · 16∶9" if _is_cg else "地点描述", "text_primary", "font_size_hud", true))
	_description = _edit(settings, 150)
	settings.add_child(UITheme.label("项目画风", "text_primary", "font_size_hud", true))
	_style = _edit(settings, 112)
	_reference = ReferencePicker.new([])
	_reference.set_enabled(false)
	_reference.preview_requested.connect(style_reference_preview_requested.emit.bind(_reference))
	settings.add_child(_reference)
	if _is_cg:
		_cast = VBoxContainer.new()
		settings.add_child(_cast)
		_reference.automatic_changed.connect(_cast.set_visible)
	var generate_row := HFlowContainer.new()
	settings.add_child(generate_row)
	_count = OptionButton.new()
	for count in [1, 2, 4]:
		_count.add_item("%d 张" % count, count)
	_count.select(1)
	_count.item_selected.connect(func(_index: int) -> void: _update_estimate())
	generate_row.add_child(_count)
	_generate = UIButton.new("生成候选", "primary", "image")
	_generate.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_generate.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_generate.pressed.connect(func() -> void:
		var params: Dictionary = {
			"count": _count.get_selected_id(), "description": _description.text,
			"reference": _reference.selection(),
		}
		if _is_cg and params.reference.is_empty():
			var ids: Array[String] = []
			for child in _cast.get_children():
				if child is CheckBox and child.button_pressed:
					ids.append(child.get_meta("character"))
			params.reference = {"kind": "cast", "ids": ids}
		if _style.text != _initial_style:
			params["style"] = _style.text
		generate_requested.emit(params)
	)
	generate_row.add_child(_generate)
	_estimate = UITheme.label("", "text_muted", "font_size_hud")
	_estimate.custom_minimum_size.x = UITheme.fsize("font_size_hud") * 5
	_estimate.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	_estimate.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	_estimate.clip_text = true
	_estimate.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	generate_row.add_child(_estimate)
	_message = UITheme.label("", "text_muted", "font_size_hud")
	_message.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	settings.add_child(_message)

	_delete = _action("删除候选", "secondary", "delete")
	_pin = _action("用作项目画风参考", "secondary", "reference")
	_pin.visible = not location.begins_with("item.") and not location.begins_with("cg.")
	_adopt = _action("选用候选", "primary", "adopt")
	_apply = _action("应用到故事包", "secondary", "apply")
	set_status("", true)


func _edit(parent: VBoxContainer, height: int) -> TextEdit:
	var edit := TextEdit.new()
	edit.custom_minimum_size.y = UITheme.px(height)
	edit.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	parent.add_child(edit)
	return edit


func _action(label: String, variant: String, action: String) -> UIButton:
	var button: UIButton = add_footer_button(label, variant)
	button.pressed.connect(func() -> void: action_requested.emit(action, _selected_candidate()))
	return button


func _build_stage() -> void:
	var viewport := SubViewport.new()
	viewport.size = Vector2i(1280, 720)
	viewport.render_target_update_mode = SubViewport.UPDATE_WHEN_VISIBLE
	_frame.add_child(viewport)
	_textures = PreviewTextures.new()
	viewport.add_child(_textures)
	_stage = StageScript.new()
	_stage.hide()
	viewport.add_child(_stage)
	_dialogue = DialogueScript.new()
	_dialogue.z_index = 14
	_dialogue.hide()
	viewport.add_child(_dialogue)
	_frame.texture = viewport.get_texture()


func show_inventory(data: Dictionary, preferred: String = "") -> void:
	_locked = bool(data.get("locked", false))
	_pending = bool(data.get("pending", false))
	_reference_active = bool(data.get("is_style_reference", false))
	_has_selected = data.get("selected") is Dictionary
	preview_character = str(data.get("preview_character", ""))
	var name: String = str(data.get("preview_character_name", ""))
	_stage.bind_package(_textures, {"characters_by_id": {"preview": {"display_name": name}}})
	_dialogue.present("dialogue", name, UITheme.col("accent"))
	_dialogue.body.text = "前面就是这里了。"
	_dialogue.hint_row.hide()
	_description.text = str(data.get("prompt", ""))
	_style.text = str(data.get("visual_style", ""))
	_initial_style = _style.text
	_unit_price = float(data.get("unit_price", 0.0))
	_update_estimate()
	if not _inventory_loaded:
		var source: String = str(data.get("reference_name", ""))
		var reference_label: String = {"background": "背景", "project": "作品画风"}.get(data.get("reference_kind"), "定妆照")
		var automatic: String = "自动 · %s %s" % [reference_label, source] if source != "" else "自动参考"
		if _is_cg:
			automatic = "登场角色定妆照（可多选）"
			if data.get("cast", []).is_empty():
				_cast.add_child(UITheme.label("未标注登场角色，可手动选择参考图。", "text_muted", "font_size_hud"))
			for member in data.get("cast", []):
				var check := CheckBox.new()
				var outfit := "" if member.get("variant", "default") == "default" else " · " + str(member.outfit_label)
				check.text = str(member.name) + outfit + ("" if member.ready else " · 缺定妆照，仅用文字")
				check.tooltip_text = str(member.get("appearance", ""))
				check.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
				check.set_meta("character", member.id)
				check.disabled = not member.ready
				check.button_pressed = member.ready
				_cast.add_child(check)
				if member.ready:
					check.add_theme_constant_override("icon_max_width", int(UITheme.px(44)))
					style_reference_preview_requested.emit({
						"kind": "portrait", "id": member.id, "variant": member.get("variant", "default")
					}, 0, check)
		_reference.add_project_references(data.get("style_references", []), automatic)
		_reference.set_enabled(true)
		_inventory_loaded = true
	_choices.clear()
	_choices.add_item("当前 CG" if _is_cg else "当前背景")
	_choices.set_item_metadata(0, "")
	var candidates: Array = data.get("candidates", [])
	var index: int = 0
	for candidate in candidates:
		var id: String = str(candidate.get("id", ""))
		var kind: String = str(candidate.get("reference_kind", ""))
		var source_label: String = str({"background": "参考背景", "portrait": "参考立绘", "file": "本地参考"}.get(kind, "纯文字"))
		if kind == "cast":
			source_label = "定妆照 · " + "、".join(candidate.get("reference_names", []))
		_choices.add_item("候选 %d · %s" % [_choices.item_count, source_label])
		var choice: int = _choices.item_count - 1
		_choices.set_item_metadata(choice, id)
		if id == preferred:
			index = choice
	_choices.select(index)
	set_status("该素材已锁定" if _locked else "")
	_request_preview()


func _selected_candidate() -> String:
	return str(_choices.get_item_metadata(_choices.selected)) if _choices.selected >= 0 else ""


func _update_estimate() -> void:
	var cost: float = _unit_price * _count.get_selected_id()
	_estimate.text = "约 ¥%.2f" % cost if cost > 0 else ""
	_estimate.tooltip_text = _estimate.text


func _request_preview() -> void:
	_revision += 1
	_textures.background = null
	_stage.bg_front.texture = null
	_stage.hide()
	_dialogue.hide()
	_empty.text = "正在载入画面…"
	_empty.show()
	_set_preview_loading(true)
	_refresh_buttons()
	preview_requested.emit(_selected_candidate(), _revision)


func is_current_preview(revision: int) -> bool:
	return revision == _revision


func _set_preview_loading(loading: bool) -> void:
	_loading.indeterminate = loading
	_loading.modulate.a = 1.0 if loading else 0.0


func show_preview(background: Texture2D, portrait: Texture2D, revision: int) -> void:
	if revision != _revision:
		return
	_set_preview_loading(false)
	_textures.background = background
	_textures.portrait = portrait
	_empty.text = "还没有可预览的 CG" if _is_cg else "还没有可预览的背景"
	_empty.visible = background == null
	_render_stage()
	_refresh_buttons()


func _render_stage() -> void:
	var raw: bool = _mode.selected == 0
	var night: bool = _mode.selected == 2
	_stage.apply_scene_atmosphere({"time_of_day": "night" if night else "afternoon", "weather": "rain" if night else "clear"})
	_stage.visible = _textures.background != null
	_stage.bottom_scrim.visible = not raw
	_stage.vignette_rect.visible = not raw
	_stage.set_background("preview", 0.0, "cut")
	_dialogue.visible = _stage.visible and not raw
	if _dialogue.visible and _textures.portrait != null:
		_stage.show_or_update_character("preview", "L2", "neutral", "default", "right", false, "", "cut", 0.0)
		_stage.focus_character("preview")
	else:
		_stage.hide_character("preview", "", "cut", 0.0)


func set_status(message: String, busy: bool = false) -> void:
	_busy = busy
	_message.text = message
	_refresh_buttons()


func show_load_error(message: String) -> void:
	_set_preview_loading(false)
	_empty.text = "画面读取失败"
	set_status(message, true)


func _refresh_buttons() -> void:
	var candidate: bool = not _selected_candidate().is_empty()
	_generate.disabled = _busy or _locked
	_delete.disabled = _busy or not candidate
	_adopt.disabled = _busy or _locked or not candidate or _textures.background == null
	_pin.disabled = _busy or not _has_selected or _reference_active
	_apply.disabled = _busy or not _pending
