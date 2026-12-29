class_name SaveGalleryModal
extends UIModal
## 多槽位图文书签存读档画廊（响应式缩略图卡片网格，SAVE / LOAD 切换）。
## 外壳由 UIModal 提供；对外信号与 open_gallery / refresh_cards 接口保持不变。

signal slot_save_requested(slot_id: String)
signal slot_load_requested(slot_id: String)

const SaveSystemScript = preload("res://scripts/save_system.gd")

var mode: String = "load"
var package_id: String = "default"
var allow_save_tab: bool = true

var _tabs: UISegmented
var _grid: GridContainer
var _audio_ref: Node = null


func _init() -> void:
	super._init("游戏存档", "", "save", Vector2(1080, 680))
	_build_content()


func bind_audio(a: Node) -> void:
	_audio_ref = a


func _build_content() -> void:
	_tabs = UISegmented.new([
		{"id": "save", "label": "保存存档", "icon": "save"},
		{"id": "load", "label": "读取存档", "icon": "folder-open"},
	], 1)
	_tabs.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
	_tabs.selected.connect(func(tab_id: String, _idx: int) -> void:
		open_gallery(package_id, tab_id, allow_save_tab)
	)
	body.add_child(_tabs)

	_grid = GridContainer.new()
	_grid.columns = 2
	_grid.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_grid.add_theme_constant_override("h_separation", UITheme.space(3))
	_grid.add_theme_constant_override("v_separation", UITheme.space(3))
	body.add_child(_grid)
	_body_scroll.resized.connect(func() -> void:
		_grid.columns = 1 if _body_scroll.size.x < UITheme.px(790) else 2
	)


func open_gallery(pkg_id: String, target_mode: String, can_save: bool = true) -> void:
	package_id = pkg_id if pkg_id != "" else "default"
	allow_save_tab = can_save
	mode = target_mode if (target_mode != "save" or can_save) else "load"
	_tabs.visible = can_save
	_tabs.select(0 if mode == "save" else 1, false)
	set_title(
		"保存游戏进度" if mode == "save" else "读取游戏进度",
		"点击槽位写入当前舞台瞬间" if mode == "save" else "点击已有记录回到当时的舞台"
	)
	refresh_cards()
	open()


func refresh_cards() -> void:
	for ch in _grid.get_children():
		_grid.remove_child(ch)
		ch.queue_free()
	for def in SaveSystemScript.all_slot_defs():
		var sid: String = str(def["id"])
		var slabel: String = str(def["label"])
		var ro_manual: bool = bool(def["readonly_manual"])
		var data: Dictionary = SaveSystemScript.read_slot(package_id, sid)
		var tex: Texture2D = SaveSystemScript.load_slot_thumbnail(package_id, sid)
		_grid.add_child(_build_slot_card(sid, slabel, ro_manual, data, tex))


func _build_slot_card(
	sid: String, slabel: String, ro_manual: bool,
	data: Dictionary, thumb: Texture2D
) -> Control:
	var has_data: bool = not data.is_empty()
	var clickable: bool = (mode == "save" and not ro_manual) or (mode == "load" and has_data)

	var card: UIPanel = UIPanel.new("inset")
	card.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	card.custom_minimum_size = Vector2(0, UITheme.px(112))
	card.modulate.a = 1.0 if clickable else 0.55
	if has_data:
		card.extra = func() -> Dictionary: return {"border": UITheme.col("accent", 0.55), "bw_left": 3}

	var hb := HFlowContainer.new()
	hb.add_theme_constant_override("h_separation", UITheme.space(4))
	hb.add_theme_constant_override("v_separation", UITheme.space(2))
	card.add_child(hb)

	var thumb_box: UIPanel = UIPanel.new("inset", func() -> Dictionary:
		return {"bg": UITheme.col("bg_primary", 0.9), "pad_h": 0.0, "pad_v": 0.0, "radius": 6.0})
	thumb_box.custom_minimum_size = Vector2(UITheme.px(160), UITheme.px(90))
	thumb_box.clip_contents = true
	if thumb != null:
		var tr: TextureRect = TextureRect.new()
		tr.texture = thumb
		tr.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		tr.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_COVERED
		thumb_box.add_child(tr)
	else:
		var empty_box: CenterContainer = CenterContainer.new()
		var empty_icon: UIIcon = UIIcon.new("image" if has_data else "bookmark", "muted", 26)
		empty_box.add_child(empty_icon)
		thumb_box.add_child(empty_box)
	hb.add_child(thumb_box)

	var meta_v: VBoxContainer = VBoxContainer.new()
	meta_v.custom_minimum_size.x = UITheme.px(124)
	meta_v.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	meta_v.alignment = BoxContainer.ALIGNMENT_CENTER
	meta_v.add_theme_constant_override("separation", UITheme.space(1))
	hb.add_child(meta_v)

	var top_r := HFlowContainer.new()
	top_r.add_theme_constant_override("h_separation", UITheme.space(2))
	top_r.add_theme_constant_override("v_separation", UITheme.space(1))
	meta_v.add_child(top_r)
	top_r.add_child(UIChip.new(slabel, "accent" if has_data else "neutral"))
	var ts_lbl: Label = Label.new()
	ts_lbl.text = str(data.get("timestamp", ""))
	ts_lbl.clip_text = true
	ts_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	ts_lbl.tooltip_text = ts_lbl.text
	ts_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	ts_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	_style_label(ts_lbl, "text_muted", UITheme.fsize("font_size_hud") - 1)
	top_r.add_child(ts_lbl)

	var sc_lbl: Label = Label.new()
	sc_lbl.text = str(data.get("scene_title", data.get("scene_id", "尚未记录"))) if has_data else ("仅自动触发写入" if ro_manual else "点击此处保存当前进度")
	sc_lbl.clip_text = true
	sc_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	sc_lbl.tooltip_text = sc_lbl.text
	_style_label(sc_lbl, "text_primary" if has_data else "text_muted", UITheme.fsize(), true)
	meta_v.add_child(sc_lbl)

	var ex_lbl: Label = Label.new()
	ex_lbl.text = str(data.get("excerpt", ""))
	ex_lbl.clip_text = true
	ex_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_style_label(ex_lbl, "text_muted", UITheme.fsize("font_size_hud"))
	meta_v.add_child(ex_lbl)

	if clickable:
		var overlay_btn: Button = Button.new()
		overlay_btn.flat = true
		overlay_btn.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
		overlay_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		var hover_sb: StyleBox = UITheme.style_with("panel.inset", {
			"bg": UITheme.col("accent", 0.12), "border": UITheme.col("accent"), "border_width": 1.0,
		})
		overlay_btn.add_theme_stylebox_override("hover", hover_sb)
		overlay_btn.add_theme_stylebox_override("pressed", hover_sb)
		overlay_btn.add_theme_stylebox_override("normal", StyleBoxEmpty.new())
		overlay_btn.add_theme_stylebox_override("focus", UITheme.style("focus"))
		overlay_btn.mouse_entered.connect(func() -> void: UITheme.play_sfx("ui_hover"))
		overlay_btn.pressed.connect(func() -> void:
			if mode == "save":
				slot_save_requested.emit(sid)
			else:
				slot_load_requested.emit(sid)
		)
		card.add_child(overlay_btn)
	return card


func _style_label(lbl: Label, color_key: String, font_size: int, bold: bool = false) -> void:
	lbl.add_theme_font_override("font", UITheme.font("body", bold))
	lbl.add_theme_font_size_override("font_size", font_size)
	lbl.add_theme_color_override("font_color", UITheme.col(color_key))
