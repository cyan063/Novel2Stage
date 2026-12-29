class_name UICenterNarration
extends ColorRect
## 全屏旁白独占舞台，只淡入正文。超长原文仍能滚动阅读。

var label := Label.new()
var _scroll := ScrollContainer.new()
var _tween: Tween
var reading_scale: float = 1.0
var _reading_family: String = ""
var _reading_color: String = ""
var is_read_line: bool = false
var tint_read_enabled: bool = true


func _init() -> void:
	visible = false
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	mouse_filter = Control.MOUSE_FILTER_PASS
	add_to_group(UITheme.GROUP)

	_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	_scroll.mouse_filter = Control.MOUSE_FILTER_PASS
	add_child(_scroll)
	label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	label.size_flags_vertical = Control.SIZE_EXPAND_FILL
	label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	label.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	label.visible_characters_behavior = TextServer.VC_CHARS_AFTER_SHAPING
	label.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_scroll.add_child(label)
	resized.connect(_layout_text)
	refresh_theme()


func show_text(text_str: String, animate: bool = true) -> void:
	if _tween != null and _tween.is_valid():
		_tween.kill()
	label.text = text_str
	label.visible_characters = -1
	_scroll.scroll_vertical = 0
	show()
	_layout_text()
	label.modulate = Color.WHITE
	if animate:
		label.modulate.a = 0.0
		_tween = UITheme.tween_prop(label, "modulate", Color.WHITE, "slow")


func hide_now() -> void:
	if _tween != null and _tween.is_valid():
		_tween.kill()
	hide()


func refresh_theme() -> void:
	color = UITheme.col("bg_primary", 1.0)
	label.add_theme_font_override("font", UITheme.reading_font("title", false, _reading_family))
	_layout_text()
	_apply_read_color()


func _layout_text() -> void:
	if size.x <= 0 or size.y <= 0:
		return
	var base := UITheme.reading_fsize("font_size_title") * minf(1.0, size.y / 1080.0)
	var font_size := maxi(18, roundi(maxf(24.0, base) * reading_scale))
	label.add_theme_font_size_override("font_size", font_size)
	label.add_theme_constant_override("line_spacing", roundi(font_size * 0.42))
	var width := minf(size.x * 0.78, font_size * 26.0)
	# 均分行宽，避免只剩一两个字落在最后一行。
	if not label.text.is_empty() and "\n" not in label.text:
		var length := label.get_theme_font("font").get_string_size(label.text, HORIZONTAL_ALIGNMENT_LEFT, -1, font_size).x
		if length > width:
			var rows := ceilf(length / width)
			width = minf(width, ceilf(length / rows / font_size) * font_size)
	_scroll.size = Vector2(floorf(width), floorf(size.y * 0.84))
	_scroll.position = ((size - _scroll.size) * 0.5).floor()


func set_reading_font(family: String, color_str: String) -> void:
	if family == _reading_family and color_str == _reading_color:
		return
	_reading_family = family
	_reading_color = color_str
	refresh_theme()


func apply_reading_scale(scale_val: float) -> void:
	reading_scale = clampf(scale_val, 0.80, 1.40)
	_layout_text()


func set_read_state(read_already: bool, enable_tint: bool = true) -> void:
	is_read_line = read_already
	tint_read_enabled = enable_tint
	_apply_read_color()


func _apply_read_color() -> void:
	var c: Color = Color.from_string(_reading_color, UITheme.theme_color("text_primary"))
	if is_read_line and tint_read_enabled:
		c = UITheme.col("accent").lerp(c, 0.32) if not UITheme.is_light else UITheme.col("accent").darkened(0.15)
	label.add_theme_color_override("font_color", c)
