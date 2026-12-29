class_name UILocationCard
extends PanelContainer
## 地点卷签：进入新场景时短暂显示场景名与时空天气，自动淡出。

var _title: Label
var _meta: Label
var _tween: Tween = null


func _init() -> void:
	visible = false
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	z_index = 8
	var box: VBoxContainer = VBoxContainer.new()
	box.add_theme_constant_override("separation", 2)
	box.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(box)
	_title = Label.new()
	_title.mouse_filter = Control.MOUSE_FILTER_IGNORE
	box.add_child(_title)
	_meta = Label.new()
	_meta.mouse_filter = Control.MOUSE_FILTER_IGNORE
	box.add_child(_meta)
	add_to_group(UITheme.GROUP)
	refresh_theme()


func show_card(title: String, meta: String, seconds: float = 2.6) -> void:
	_title.text = title
	_meta.text = meta
	_meta.visible = meta != ""
	reset_size()
	visible = true
	if _tween != null and _tween.is_valid():
		_tween.kill()
	var d: float = UITheme.dur("normal")
	modulate.a = 0.0 if d > 0.0 else 1.0
	_tween = create_tween()
	if d > 0.0:
		_tween.tween_property(self, "modulate:a", 1.0, d)
	_tween.tween_interval(seconds)
	_tween.tween_property(self, "modulate:a", 0.0, maxf(d, 0.01) * 2.0)
	_tween.tween_callback(func() -> void: visible = false)


func hide_now() -> void:
	if _tween != null and _tween.is_valid():
		_tween.kill()
	visible = false


func refresh_theme() -> void:
	if _title == null:
		return
	add_theme_stylebox_override("panel", UITheme.style("loccard"))
	_title.add_theme_font_override("font", UITheme.font("title", true))
	_title.add_theme_font_size_override("font_size", UITheme.fsize("font_size_base") + 2)
	_title.add_theme_color_override("font_color", UITheme.col("text_primary"))
	_meta.add_theme_font_override("font", UITheme.font("body"))
	_meta.add_theme_font_size_override("font_size", UITheme.fsize("font_size_hud") - 1)
	_meta.add_theme_color_override("font_color", UITheme.col("accent"))