class_name UISlider
extends HSlider
## 主题化滑块：轨道 + 已填充段 + 圆形滑块，读取 UITheme 令牌。

func _init(p_min: float = 0.0, p_max: float = 1.0, p_step: float = 0.01, p_value: float = 0.0) -> void:
	min_value = p_min
	max_value = p_max
	step = p_step
	value = p_value
	size_flags_vertical = Control.SIZE_SHRINK_CENTER
	mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	add_to_group(UITheme.GROUP)
	_apply_style()


func _ready() -> void:
	_apply_style()


func refresh_theme() -> void:
	_apply_style()


func _apply_style() -> void:
	var track_h: int = maxi(4, UITheme.px(6))
	var track: StyleBoxFlat = StyleBoxFlat.new()
	track.bg_color = UITheme.col("text_muted", 0.22)
	track.set_corner_radius_all(track_h)
	track.content_margin_top = float(track_h) * 0.5
	track.content_margin_bottom = float(track_h) * 0.5
	var fill: StyleBoxFlat = StyleBoxFlat.new()
	fill.bg_color = UITheme.col("accent")
	fill.set_corner_radius_all(track_h)
	fill.content_margin_top = float(track_h) * 0.5
	fill.content_margin_bottom = float(track_h) * 0.5
	add_theme_stylebox_override("slider", track)
	add_theme_stylebox_override("grabber_area", fill)
	add_theme_stylebox_override("grabber_area_highlight", fill)
	var knob_d: int = UITheme.px(18)
	var knob: Image = Image.create(knob_d * 2, knob_d * 2, false, Image.FORMAT_RGBA8)
	knob.fill(Color(0, 0, 0, 0))
	var center: Vector2 = Vector2(knob_d, knob_d)
	for y in range(knob_d * 2):
		for x in range(knob_d * 2):
			var dist: float = Vector2(x + 0.5, y + 0.5).distance_to(center)
			if dist <= float(knob_d) - 1.0:
				knob.set_pixel(x, y, Color.WHITE if UITheme.is_light else UITheme.col("text_primary"))
			elif dist <= float(knob_d):
				knob.set_pixel(x, y, Color(1, 1, 1, float(knob_d) - dist))
	var tex: ImageTexture = ImageTexture.create_from_image(knob)
	add_theme_icon_override("grabber", tex)
	add_theme_icon_override("grabber_highlight", tex)
	add_theme_icon_override("grabber_disabled", tex)
	add_theme_constant_override("center_grabber", 0)
	custom_minimum_size.y = float(knob_d)