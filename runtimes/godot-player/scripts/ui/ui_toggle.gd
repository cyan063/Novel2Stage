class_name UIToggle
extends Button
## 开关：轨道 + 滑块，状态通过 `toggled` 信号传出。

const TRACK_W: float = 44.0
const TRACK_H: float = 24.0

var _knob_x: float = 0.0
var _knob_tween: Tween


func _init(p_on: bool = false) -> void:
	toggle_mode = true
	button_pressed = p_on
	text = ""
	flat = true
	for state in ["focus", "hover", "hover_pressed"]:
		add_theme_stylebox_override(state, StyleBoxEmpty.new())
	focus_mode = Control.FOCUS_ALL
	mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	_knob_x = 1.0 if p_on else 0.0
	add_to_group(UITheme.GROUP)
	toggled.connect(_on_toggled)


func _ready() -> void:
	_sync_size()


func _sync_size() -> void:
	custom_minimum_size = Vector2(UITheme.px(TRACK_W), UITheme.px(TRACK_H))


func _on_toggled(on: bool) -> void:
	_stop_knob_tween()
	var d: float = UITheme.dur("fast")
	if d <= 0.0:
		_knob_x = 1.0 if on else 0.0
		queue_redraw()
		return
	_knob_tween = create_tween()
	_knob_tween.tween_method(func(v: float) -> void:
		_knob_x = v
		queue_redraw(), _knob_x, 1.0 if on else 0.0, d)


func set_toggled_silently(on: bool) -> void:
	_stop_knob_tween()
	set_pressed_no_signal(on)
	_knob_x = 1.0 if on else 0.0
	queue_redraw()


func _stop_knob_tween() -> void:
	if _knob_tween != null and _knob_tween.is_valid():
		_knob_tween.kill()


func refresh_theme() -> void:
	_sync_size()
	queue_redraw()


func _draw() -> void:
	# 同行按钮撑高点击区域时，滑轨仍保持原来的长宽比。
	var track := Rect2(((size - custom_minimum_size) * 0.5).floor(), custom_minimum_size)
	var accent: Color = UITheme.col("accent")
	var off_col := UITheme.col("text_muted", 0.45)
	var mix_col := off_col.lerp(accent, _knob_x)
	if is_hovered() and not disabled:
		mix_col = mix_col.lerp(UITheme.col("text_primary"), 0.12)
	var sb: StyleBoxFlat = StyleBoxFlat.new()
	sb.bg_color = mix_col
	sb.set_corner_radius_all(roundi(track.size.y * 0.5))
	sb.anti_aliasing = true
	draw_style_box(sb, track)
	var half := track.size.y * 0.5
	var x := lerpf(track.position.x + half, track.end.x - half, _knob_x)
	var knob := UITheme.col("text_primary").lerp(UITheme.col("bg_primary"), _knob_x)
	draw_circle(Vector2(x, track.get_center().y), half * 0.72, knob, true, -1, true)
	if has_focus():
		var ring := track.grow(UITheme.px(4))
		draw_style_box(UITheme.style_with("focus", {"radius": ring.size.y * 0.5}), ring)
