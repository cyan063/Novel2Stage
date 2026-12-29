class_name UIBookCard
extends Button
## 书架作品卡片：左侧封面图（或书名首字色块）+ 书名 + 状态胶囊 + 底部进度细条。
## 支持自定义封面图 `set_cover_texture(tex)` 与紧凑平铺模式 `compact = true`。

var title_text: String = "":
	set(value):
		title_text = value
		_apply_style()
var phase_text: String = "":
	set(value):
		phase_text = value
		_apply_style()
var phase_tone: String = "neutral":
	set(value):
		phase_tone = value
		_apply_style()
var progress: float = 0.0:
	set(value):
		progress = clampf(value, 0.0, 1.0)
		_apply_style()
var selected: bool = false:
	set(value):
		selected = value
		_apply_style()
var compact: bool = false:
	set(value):
		compact = value
		_apply_style()
var cover_texture: Texture2D = null:
	set(value):
		cover_texture = value
		_apply_style()

var _cover: PanelContainer
var _cover_tex_rect: TextureRect
var _cover_lbl: Label
var _title_lbl: Label
var _chip: UIChip
var _bar: UIProgress


func _init(p_title: String = "", p_phase: String = "", p_tone: String = "neutral", p_progress: float = 0.0, p_compact: bool = false) -> void:
	title_text = p_title
	phase_text = p_phase
	phase_tone = p_tone
	progress = p_progress
	compact = p_compact
	custom_minimum_size = Vector2(0, UITheme.px(80 if compact else 114))
	size_flags_horizontal = Control.SIZE_EXPAND_FILL
	focus_mode = Control.FOCUS_ALL
	mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	add_to_group(UITheme.GROUP)
	_build()


func _build() -> void:
	var row: HBoxContainer = HBoxContainer.new()
	row.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	row.offset_left = UITheme.space(2.5)
	row.offset_right = -UITheme.space(2.5)
	row.offset_top = UITheme.space(1.5)
	row.offset_bottom = -UITheme.space(1.5)
	row.add_theme_constant_override("separation", UITheme.space(2.5))
	row.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(row)

	_cover = PanelContainer.new()
	_cover.clip_contents = true
	_cover.mouse_filter = Control.MOUSE_FILTER_IGNORE
	row.add_child(_cover)

	_cover_tex_rect = TextureRect.new()
	_cover_tex_rect.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	_cover_tex_rect.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_COVERED
	_cover_tex_rect.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_cover_tex_rect.visible = false
	_cover.add_child(_cover_tex_rect)

	_cover_lbl = Label.new()
	_cover_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_cover_lbl.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	_cover_lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_cover.add_child(_cover_lbl)

	var col: VBoxContainer = VBoxContainer.new()
	col.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	col.alignment = BoxContainer.ALIGNMENT_CENTER
	col.add_theme_constant_override("separation", UITheme.space(1))
	col.mouse_filter = Control.MOUSE_FILTER_IGNORE
	row.add_child(col)

	_title_lbl = Label.new()
	_title_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_title_lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
	col.add_child(_title_lbl)

	var meta_row: HBoxContainer = HBoxContainer.new()
	meta_row.mouse_filter = Control.MOUSE_FILTER_IGNORE
	col.add_child(meta_row)
	_chip = UIChip.new(phase_text, phase_tone)
	_chip.mouse_filter = Control.MOUSE_FILTER_IGNORE
	meta_row.add_child(_chip)

	_bar = UIProgress.new()
	_bar.custom_minimum_size = Vector2(0, UITheme.px(4))
	_bar.value = progress
	_bar.mouse_filter = Control.MOUSE_FILTER_IGNORE
	col.add_child(_bar)
	_apply_style()


func _hash_hue() -> float:
	var h: int = 0
	for ch in title_text:
		h = (h * 31 + ch.unicode_at(0)) % 360
	return float(h) / 360.0


func refresh_theme() -> void:
	_apply_style()


func _apply_style() -> void:
	if _cover == null:
		return
	_cover.custom_minimum_size = Vector2(UITheme.px(46 if compact else 64), UITheme.px(58 if compact else 84))
	var accent: Color = UITheme.col("accent")
	var cover_col: Color = Color.from_hsv(_hash_hue(), 0.38, 0.52 if not UITheme.is_light else 0.62)
	_cover.add_theme_stylebox_override("panel", UITheme.style_with("panel.plain", {
		"bg": cover_col, "radius": minf(float(UITheme.radius()), 6.0), "bw_left": 0 if cover_texture != null else 4,
		"border": cover_col.darkened(0.35), "border_width": 0.0, "pad_h": 0.0, "pad_v": 0.0,
	}))
	if cover_texture != null:
		_cover_tex_rect.texture = cover_texture
		_cover_tex_rect.visible = true
		_cover_lbl.visible = false
	else:
		_cover_tex_rect.visible = false
		_cover_lbl.visible = true
		_cover_lbl.text = title_text.substr(0, 1) if title_text != "" else "?"
		_cover_lbl.add_theme_font_override("font", UITheme.font("title", true))
		_cover_lbl.add_theme_font_size_override("font_size", UITheme.fsize("font_size_base") if compact else (UITheme.fsize("font_size_title") - 16))
		_cover_lbl.add_theme_color_override("font_color", Color.WHITE)

	_title_lbl.text = "《%s》" % title_text
	_title_lbl.add_theme_font_override("font", UITheme.font("title", true))
	_title_lbl.add_theme_font_size_override("font_size", UITheme.fsize("font_size_hud" if compact else "font_size_base"))
	_title_lbl.add_theme_color_override("font_color", UITheme.col("text_primary"))
	_chip.text = phase_text
	_chip.tone = phase_tone
	_bar.value = progress
	_bar.visible = not compact

	var base: Dictionary = {"bg": UITheme.col("accent", 0.14) if selected else UITheme.col("bg_panel", 0.65),
		"border": accent if selected else UITheme.col("border", 0.65), "border_width": 1.0,
		"bw_left": 4 if selected else 1, "pad_h": 0.0, "pad_v": 0.0}
	var hover: Dictionary = base.duplicate()
	if not selected:
		hover["bg"] = UITheme.col("text_primary", 0.06)
	add_theme_stylebox_override("normal", UITheme.style_with("panel.plain", base))
	add_theme_stylebox_override("hover", UITheme.style_with("panel.plain", hover))
	add_theme_stylebox_override("pressed", UITheme.style_with("panel.plain", hover))
	add_theme_stylebox_override("focus", UITheme.style("focus"))
