class_name UIChapterCard
extends Control
## 幕间章节卡：虚化的下一幕背景 + 上下遮幅 + 大号章名 + 笔画划线（设计文档 6.9.11，P1）。

signal finished

var _bg_tex: TextureRect
var _dim: ColorRect
var _bar_top: ColorRect
var _bar_bot: ColorRect
var _col: VBoxContainer
var _act: Label
var _title: Label
var _rule: ColorRect
var _sub: Label
var _tween: Tween = null
var _hold: float = 0.85
var _dismissing: bool = false


func _init() -> void:
	visible = false
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	mouse_filter = Control.MOUSE_FILTER_STOP
	add_to_group(UITheme.GROUP)

	_bg_tex = TextureRect.new()
	_bg_tex.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_bg_tex.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	_bg_tex.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_COVERED
	_bg_tex.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(_bg_tex)

	_dim = ColorRect.new()
	_dim.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_dim.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(_dim)

	_bar_top = ColorRect.new()
	_bar_top.anchor_right = 1.0
	_bar_top.anchor_bottom = 0.0
	_bar_top.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(_bar_top)
	_bar_bot = ColorRect.new()
	_bar_bot.anchor_right = 1.0
	_bar_bot.anchor_top = 1.0
	_bar_bot.anchor_bottom = 1.0
	_bar_bot.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(_bar_bot)

	var center: CenterContainer = CenterContainer.new()
	center.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	center.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(center)
	_col = VBoxContainer.new()
	_col.alignment = BoxContainer.ALIGNMENT_CENTER
	_col.add_theme_constant_override("separation", 14)
	_col.mouse_filter = Control.MOUSE_FILTER_IGNORE
	center.add_child(_col)

	_act = Label.new()
	_act.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_act.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_col.add_child(_act)
	_title = Label.new()
	_title.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_title.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_title.custom_minimum_size = Vector2(900, 0)
	_title.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_col.add_child(_title)
	_rule = ColorRect.new()
	_rule.custom_minimum_size = Vector2(40, 2)
	_rule.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
	_rule.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_col.add_child(_rule)
	_sub = Label.new()
	_sub.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_sub.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_col.add_child(_sub)
	gui_input.connect(func(ev: InputEvent) -> void:
		if ev is InputEventMouseButton and ev.pressed:
			dismiss()
	)
	refresh_theme()


func play(act_label: String, main_title: String, sub_title: String, backdrop: Texture2D = null) -> void:
	_kill()
	_dismissing = false
	mouse_filter = Control.MOUSE_FILTER_STOP
	_act.text = act_label
	_act.visible = not act_label.is_empty()
	_title.text = main_title
	_sub.text = sub_title
	_sub.visible = sub_title != ""
	_bg_tex.texture = backdrop
	_bg_tex.visible = backdrop != null
	_dim.color.a = 0.93 if backdrop != null else 1.0
	visible = true
	modulate.a = 1.0
	UITheme.play_sfx("eyecatch")
	var slow: float = UITheme.dur("slow")
	var norm: float = UITheme.dur("normal")
	if slow <= 0.0:
		_rule.custom_minimum_size.x = 240.0
		_title.modulate.a = 1.0
		_act.modulate.a = 1.0
		_sub.modulate.a = 1.0
		_tween = create_tween()
		_tween.tween_interval(_hold)
		_tween.tween_callback(dismiss)
		return
	_rule.custom_minimum_size.x = 0.0
	_act.modulate.a = 0.0
	_title.modulate.a = 0.0
	_sub.modulate.a = 0.0
	_bar_top.offset_bottom = 0.0
	_bar_bot.offset_top = 0.0
	var bar_h: float = size.y * 0.1
	_tween = create_tween().set_parallel(true).set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
	_tween.tween_property(_bar_top, "offset_bottom", bar_h, slow)
	_tween.tween_property(_bar_bot, "offset_top", -bar_h, slow)
	_tween.tween_property(_act, "modulate:a", 1.0, norm).set_delay(0.08)
	_tween.tween_property(_title, "modulate:a", 1.0, slow).set_delay(0.16)
	_tween.tween_property(_rule, "custom_minimum_size:x", 260.0, slow).set_delay(0.3)
	_tween.tween_property(_sub, "modulate:a", 1.0, slow).set_delay(0.46)
	var seq: Tween = create_tween()
	seq.tween_interval(slow + 0.46 + _hold)
	seq.tween_callback(dismiss)
	set_meta("seq", seq)


func dismiss(instant: bool = false) -> void:
	if not visible:
		return
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	if instant or _dismissing:
		_finish()
		return
	_kill()
	var d: float = UITheme.dur("normal")
	if d <= 0.0:
		_finish()
		return
	_dismissing = true
	_tween = create_tween()
	_tween.tween_property(self, "modulate:a", 0.0, d)
	_tween.tween_callback(_finish)


func _finish() -> void:
	cancel()
	finished.emit()


func cancel() -> void:
	_kill()
	_dismissing = false
	visible = false
	modulate.a = 1.0
	mouse_filter = Control.MOUSE_FILTER_IGNORE


func _kill() -> void:
	if _tween != null and _tween.is_valid():
		_tween.kill()
	_tween = null
	if has_meta("seq"):
		var seq: Tween = get_meta("seq") as Tween
		if seq != null and seq.is_valid():
			seq.kill()
		remove_meta("seq")


func refresh_theme() -> void:
	if _col == null:
		return
	var bg: Color = UITheme.col("bg_primary")
	_dim.color = Color(bg.r, bg.g, bg.b, 0.93)
	_bar_top.color = Color(0, 0, 0, 0.0 if UITheme.is_light else 0.82)
	_bar_bot.color = _bar_top.color
	_act.add_theme_font_override("font", UITheme.font("body"))
	_act.add_theme_font_size_override("font_size", UITheme.fsize("font_size_hud") + 1)
	_act.add_theme_color_override("font_color", UITheme.col("accent"))
	_title.add_theme_font_override("font", UITheme.font("title", true))
	_title.add_theme_font_size_override("font_size", UITheme.fsize("font_size_title"))
	_title.add_theme_color_override("font_color", UITheme.col("text_primary"))
	_rule.color = UITheme.col("accent")
	_sub.add_theme_font_override("font", UITheme.font("body"))
	_sub.add_theme_font_size_override("font_size", UITheme.fsize("font_size_base"))
	_sub.add_theme_color_override("font_color", UITheme.col("text_muted"))
