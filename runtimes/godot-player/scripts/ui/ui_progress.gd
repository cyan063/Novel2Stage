class_name UIProgress
extends Control
## 线性进度条，支持不定进度（indeterminate）。

var value: float = 0.0:
	set(v):
		value = clampf(v, 0.0, 1.0)
		queue_redraw()
var indeterminate: bool = false:
	set(v):
		indeterminate = v
		set_process(v)
		queue_redraw()
var tone: String = "accent"
var _phase: float = 0.0
var _flowing: bool = false
var _display_value: float = 0.0


func _init() -> void:
	custom_minimum_size = Vector2(0, 8)
	size_flags_horizontal = Control.SIZE_EXPAND_FILL
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	set_process(false)
	add_to_group(UITheme.GROUP)


func refresh_theme() -> void:
	queue_redraw()


func set_activity_motion(active: bool) -> void:
	set_process(active)
	if not _flowing or not active:
		_display_value = value
	_flowing = active and not indeterminate
	queue_redraw()


func _process(delta: float) -> void:
	if UITheme.reduce_motion:
		return
	_phase = fposmod(_phase + delta * (0.55 if _flowing else 0.9), 1.0)
	if _flowing:
		_display_value = lerpf(_display_value, value, 1.0 - exp(-14.0 * delta))
	queue_redraw()


func _draw() -> void:
	var h: float = size.y
	var rad: int = int(h * 0.5)
	var track: StyleBoxFlat = StyleBoxFlat.new()
	track.bg_color = UITheme.col("text_muted", 0.18)
	track.set_corner_radius_all(rad)
	draw_style_box(track, Rect2(Vector2.ZERO, size))
	var fill: StyleBoxFlat = StyleBoxFlat.new()
	fill.bg_color = UITheme.tone_color(tone) if tone != "accent" else UITheme.col("accent")
	fill.set_corner_radius_all(rad)
	var rect: Rect2
	if indeterminate:
		var w: float = size.x * 0.3
		var phase: float = 0.5 if UITheme.reduce_motion or not is_processing() else _phase
		rect = Rect2(lerpf(-w, size.x, phase), 0.0, w, h)
		rect = rect.intersection(Rect2(Vector2.ZERO, size))
	else:
		rect = Rect2(0.0, 0.0, size.x * (_display_value if _flowing else value), h)
	if rect.size.x > 0.5:
		draw_style_box(fill, rect)
		if _flowing:
			var w: float = minf(rect.size.x * 0.45, h * 7.0)
			var x: float = lerpf(-w, rect.size.x, _phase)
			var shine := Rect2(x, 0.0, w, h).intersection(rect)
			fill.bg_color = Color(1, 1, 1, 0.24 * sin(PI * _phase))
			draw_style_box(fill, shine)
