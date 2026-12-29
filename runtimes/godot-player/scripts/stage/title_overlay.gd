class_name TitleOverlay
extends Control
## 作品主标题界面：封面背景 + 衬线大标题 + 一个主按钮 + 文字菜单 + 底部图标行（设计文档 6.9.11，P1）。
## 所有颜色、字体、形态均读自 UITheme；对外信号与旧版保持一致。

signal start_new_requested()
signal continue_latest_requested(slot_id: String)
signal open_load_gallery_requested()
signal open_flowchart_requested()
signal open_codex_requested()
signal open_mod_manager_requested()
signal open_settings_requested()
signal return_studio_requested()
signal quit_game_requested()

var fallback_bg: ColorRect
var bg_rect: TextureRect
var left_scrim: TextureRect
var vignette: TextureRect
var tag_lbl: Label
var title_lbl: Label
var rule: ColorRect
var meta_lbl: Label
var primary_btn: UIButton
var secondary_btn: UIButton
var studio_btn: UIButton
var return_menu_row: UIButton
var quit_btn: UIButton
var footer_lbl: Label
var _menu_scroll: ScrollContainer
var _menu_column: VBoxContainer
var _menu_rows: Array[Button] = []
var _icon_row: HBoxContainer
var _icon_buttons: Array[UIButton] = []
var _latest_slot_id: String = ""
var _time_acc: float = 0.0
var _has_continue: bool = false
var _stamp: Label


func _init() -> void:
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	clip_contents = true
	add_to_group(UITheme.GROUP)
	_build_ui()


func _build_ui() -> void:
	fallback_bg = ColorRect.new()
	fallback_bg.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	add_child(fallback_bg)

	bg_rect = TextureRect.new()
	bg_rect.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	bg_rect.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	bg_rect.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_COVERED
	add_child(bg_rect)

	left_scrim = TextureRect.new()
	left_scrim.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	left_scrim.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	left_scrim.stretch_mode = TextureRect.STRETCH_SCALE
	add_child(left_scrim)

	vignette = TextureRect.new()
	vignette.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	vignette.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	vignette.stretch_mode = TextureRect.STRETCH_SCALE
	vignette.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(vignette)

	_menu_scroll = ScrollContainer.new()
	_menu_scroll.anchor_left = 0.075
	_menu_scroll.anchor_right = 0.46
	_menu_scroll.anchor_top = 0.1
	_menu_scroll.anchor_bottom = 0.92
	_menu_scroll.follow_focus = true
	add_child(_menu_scroll)
	var col: VBoxContainer = VBoxContainer.new()
	_menu_column = col
	col.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	col.size_flags_vertical = Control.SIZE_EXPAND_FILL
	col.add_theme_constant_override("separation", UITheme.space(3))
	_menu_scroll.add_child(col)

	tag_lbl = Label.new()
	tag_lbl.text = "INTERACTIVE  VISUAL  NOVEL"
	tag_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	col.add_child(tag_lbl)

	title_lbl = Label.new()
	title_lbl.text = "作品标题"
	title_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	title_lbl.max_lines_visible = 2
	title_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	title_lbl.mouse_filter = Control.MOUSE_FILTER_PASS
	col.add_child(title_lbl)

	var rule_row: HBoxContainer = HBoxContainer.new()
	rule_row.add_theme_constant_override("separation", UITheme.space(3))
	col.add_child(rule_row)
	rule = ColorRect.new()
	rule.custom_minimum_size = Vector2(120, 3)
	rule.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	rule_row.add_child(rule)
	_stamp = Label.new()
	_stamp.text = "印"
	rule_row.add_child(_stamp)

	meta_lbl = Label.new()
	meta_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	col.add_child(meta_lbl)

	var spacer: Control = Control.new()
	spacer.size_flags_vertical = Control.SIZE_EXPAND_FILL
	col.add_child(spacer)

	primary_btn = UIButton.new("从头开始", "primary", "play")
	primary_btn.font_key = "font_size_choice"
	primary_btn.alignment = HORIZONTAL_ALIGNMENT_LEFT
	primary_btn.custom_minimum_size.y = UITheme.px(68)
	primary_btn.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
	primary_btn.pressed.connect(_on_primary)
	col.add_child(primary_btn)

	secondary_btn = UIButton.new("从头开始", "secondary", "sparkles")
	secondary_btn.alignment = HORIZONTAL_ALIGNMENT_LEFT
	secondary_btn.custom_minimum_size.y = UITheme.px(50)
	secondary_btn.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	secondary_btn.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
	secondary_btn.pressed.connect(func() -> void: start_new_requested.emit())
	col.add_child(secondary_btn)

	var menu: VBoxContainer = VBoxContainer.new()
	menu.add_theme_constant_override("separation", UITheme.space(1.0))
	col.add_child(menu)
	_add_menu_row(menu, "读取存档", "folder-open", func() -> void: open_load_gallery_requested.emit())
	_add_menu_row(menu, "命运轨迹", "git-branch", func() -> void: open_flowchart_requested.emit())
	_add_menu_row(menu, "登场人物志", "users", func() -> void: open_codex_requested.emit())
	_add_menu_row(menu, "环境与演出设定", "settings", func() -> void: open_settings_requested.emit())
	_add_menu_row(menu, "模组与扩展", "puzzle", func() -> void: open_mod_manager_requested.emit())
	return_menu_row = _add_menu_row(menu, "返回主界面", "arrow-left", func() -> void: return_studio_requested.emit())
	quit_btn = _add_menu_row(menu, "退出游戏", "power", func() -> void: quit_game_requested.emit())

	footer_lbl = Label.new()
	footer_lbl.text = "Novel2Stage"
	footer_lbl.anchor_left = 0.075
	footer_lbl.anchor_top = 0.955
	footer_lbl.anchor_right = 0.9
	footer_lbl.anchor_bottom = 0.99
	footer_lbl.grow_vertical = Control.GROW_DIRECTION_BEGIN
	footer_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	add_child(footer_lbl)
	resized.connect(_fit_menu)
	refresh_theme_styles()


func _add_menu_row(parent: Control, label: String, icon_name: String, cb: Callable) -> UIButton:
	var row: UIButton = UIButton.new(label, "ghost", icon_name)
	row.alignment = HORIZONTAL_ALIGNMENT_LEFT
	row.custom_minimum_size.y = UITheme.px(42)
	row.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
	row.pressed.connect(cb)
	parent.add_child(row)
	_menu_rows.append(row)
	return row


func _fit_menu() -> void:
	var gutter: float = _menu_scroll.get_v_scroll_bar().get_combined_minimum_size().x
	var button_width: float = minf(UITheme.px(420), maxf(0.0, size.x * 0.85 - gutter))
	var anchor_width: float = size.x * (_menu_scroll.anchor_right - _menu_scroll.anchor_left)
	_menu_scroll.offset_right = maxf(0.0, button_width + gutter - anchor_width)
	var title_size: int = UITheme.fsize("font_size_title") + 14
	var footer_size: int = UITheme.fsize("font_size_hud") - 2
	if size.y > 0.0:
		title_size = mini(title_size, maxi(18, floori(size.y * 0.1)))
		footer_size = mini(footer_size, maxi(11, floori(size.y * 0.05)))
		_menu_column.add_theme_constant_override("separation", mini(UITheme.space(3), floori(size.y * 0.02)))
	title_lbl.add_theme_font_size_override("font_size", title_size)
	footer_lbl.add_theme_font_size_override("font_size", footer_size)
	for button in [primary_btn, secondary_btn] + _menu_rows:
		button.custom_minimum_size.x = button_width


func _add_icon_button(icon_name: String, tip: String, cb: Callable) -> UIButton:
	var b: UIButton = UIButton.new("", "icon", icon_name)
	b.tooltip_text = tip
	b.pressed.connect(cb)
	_icon_row.add_child(b)
	_icon_buttons.append(b)
	return b


func _on_primary() -> void:
	if _has_continue and _latest_slot_id != "":
		continue_latest_requested.emit(_latest_slot_id)
	else:
		start_new_requested.emit()


func configure(
	pkg: Dictionary, cover_tex: Texture2D, latest_save: Dictionary,
	from_studio: bool, audio_ref: Node, return_label: String = "返回主界面"
) -> void:
	UITheme.sfx_hook = audio_ref.play_ui_sfx if audio_ref != null else Callable()
	var manifest: Dictionary = pkg.get("manifest", {})
	title_lbl.text = str(manifest.get("title", "未命名视觉小说"))
	title_lbl.tooltip_text = title_lbl.text
	var sc_cnt: int = (pkg.get("scenes", {}) as Dictionary).size()
	var ch_cnt: int = (pkg.get("characters_by_id", {}) as Dictionary).size()
	var meta_parts: PackedStringArray = PackedStringArray()
	var authors: Variant = manifest.get("authors", [])
	if typeof(authors) == TYPE_ARRAY and not (authors as Array).is_empty():
		var first: Variant = (authors as Array)[0]
		var author_name: String = str(first.get("name", "")) if typeof(first) == TYPE_DICTIONARY else str(first)
		if author_name != "":
			meta_parts.append(author_name)
	meta_parts.append("共 %d 幕" % sc_cnt)
	meta_parts.append("%d 位登场人物" % ch_cnt)
	meta_lbl.text = "  ·  ".join(meta_parts)
	bg_rect.texture = cover_tex
	bg_rect.visible = cover_tex != null

	if return_menu_row != null:
		return_menu_row.visible = from_studio
		return_menu_row.text = return_label
	if quit_btn != null:
		quit_btn.visible = not from_studio

	if not latest_save.is_empty():
		_latest_slot_id = str(latest_save.get("slot_id", ""))
		var st_title: String = str(latest_save.get("scene_title", latest_save.get("scene_id", "")))
		_has_continue = true
		primary_btn.text = "继续阅读"
		primary_btn.icon_name = "play"
		secondary_btn.visible = true
		secondary_btn.text = "从头开始" + ("   ·   上次：" + st_title if st_title != "" else "")
	else:
		_latest_slot_id = ""
		_has_continue = false
		primary_btn.text = "开始阅读"
		primary_btn.icon_name = "play"
		secondary_btn.visible = false
	footer_lbl.text = "%s    ·    Novel2Stage" % str(manifest.get("title", ""))


func _process(delta: float) -> void:
	if not visible:
		return
	_time_acc += delta
	if bg_rect != null and bg_rect.visible and size.x > 32.0 and not UITheme.reduce_motion:
		bg_rect.pivot_offset = size * 0.5
		var s: float = 1.04 + 0.022 * sin(_time_acc * 0.22)
		bg_rect.scale = Vector2(s, s)


func refresh_theme() -> void:
	refresh_theme_styles()


func refresh_theme_styles() -> void:
	if fallback_bg == null:
		return
	_fit_menu()
	var bg: Color = UITheme.col("bg_primary")
	fallback_bg.color = bg
	bg_rect.modulate = Color(1, 1, 1, 0.95) if UITheme.is_light else Color(0.84, 0.86, 0.92, 1.0)

	var grad: Gradient = Gradient.new()
	grad.offsets = PackedFloat32Array([0.0, 0.5, 1.0])
	grad.colors = PackedColorArray([
		Color(bg.r, bg.g, bg.b, 0.96), Color(bg.r, bg.g, bg.b, 0.74), Color(bg.r, bg.g, bg.b, 0.18),
	])
	var gtex: GradientTexture2D = GradientTexture2D.new()
	gtex.gradient = grad
	gtex.width = 256
	gtex.height = 8
	gtex.fill_from = Vector2(0.0, 0.5)
	gtex.fill_to = Vector2(1.0, 0.5)
	left_scrim.texture = gtex
	var vig_strength: float = float(UITheme.lay("vignette"))
	vignette.texture = VNStyle.make_vignette_texture(Color(bg.r * 0.3, bg.g * 0.3, bg.b * 0.3, vig_strength * 1.6))

	tag_lbl.add_theme_font_override("font", UITheme.font("body", true))
	tag_lbl.add_theme_font_size_override("font_size", UITheme.fsize("font_size_hud") - 2)
	tag_lbl.add_theme_color_override("font_color", UITheme.col("accent"))
	title_lbl.add_theme_font_override("font", UITheme.font("title", true))
	title_lbl.add_theme_color_override("font_color", UITheme.col("text_primary"))
	rule.color = UITheme.col("accent")
	_stamp.add_theme_font_override("font", UITheme.font("title", true))
	_stamp.add_theme_font_size_override("font_size", UITheme.fsize("font_size_hud"))
	_stamp.add_theme_color_override("font_color", Color.WHITE)
	_stamp.add_theme_stylebox_override("normal", UITheme.style_with("chip.danger", {
		"bg": UITheme.col("seal"), "border": UITheme.col("seal"), "radius": 3.0, "pad_h": 6.0, "pad_v": 2.0,
	}))
	_stamp.visible = str(UITheme.lay("continue_indicator")) == "seal"
	meta_lbl.add_theme_font_override("font", UITheme.font("body"))
	meta_lbl.add_theme_font_size_override("font_size", UITheme.fsize("font_size_base"))
	meta_lbl.add_theme_color_override("font_color", UITheme.col("text_muted"))
	footer_lbl.add_theme_font_override("font", UITheme.font("body"))
	footer_lbl.add_theme_color_override("font_color", UITheme.col("text_muted", 0.7))
