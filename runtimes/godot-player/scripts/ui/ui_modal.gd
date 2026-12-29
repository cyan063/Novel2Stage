class_name UIModal
extends Control
## 统一模态脚手架：遮罩、标题/副标题、关闭按钮、ESC 关闭、开合动画，以及 `body` / `footer` 内容插槽。
## 所有弹窗都应继承或组合它，保证主题切换、键盘与动效行为一致（设计文档 6.9.11）。

signal closed
signal opened

var title_text: String = ""
var subtitle_text: String = ""
var icon_name: String = ""
var card_size: Vector2 = Vector2(960, 640)
var close_on_backdrop: bool = true

var card: PanelContainer
var body: VBoxContainer
var footer: HFlowContainer
var _backdrop: ColorRect
var _layout: VBoxContainer
var _body_scroll: ScrollContainer
var _title_lbl: Label
var _sub_lbl: Label
var _icon: UIIcon
var _close_btn: UIButton
var _head_rule: ColorRect
var _tween: Tween = null
var _compact: bool
var _tight: bool


func _init(p_title: String = "", p_subtitle: String = "", p_icon: String = "", p_size: Vector2 = Vector2(960, 640), compact: bool = false) -> void:
	title_text = p_title
	subtitle_text = p_subtitle
	icon_name = p_icon
	card_size = p_size
	_compact = compact
	_tight = compact
	visible = false
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	mouse_filter = Control.MOUSE_FILTER_STOP
	focus_mode = Control.FOCUS_ALL
	add_to_group(UITheme.GROUP)
	_build()


func _build() -> void:
	_backdrop = ColorRect.new()
	_backdrop.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_backdrop.gui_input.connect(_on_backdrop_input)
	add_child(_backdrop)

	card = PanelContainer.new()
	card.clip_contents = true
	card.size = card_size
	card.mouse_filter = Control.MOUSE_FILTER_STOP
	add_child(card)
	resized.connect(_fit_card)

	# Keep the header and actions accessible even if they exceed a very small window.
	var holder: ScrollContainer = ScrollContainer.new()
	holder.follow_focus = true
	card.add_child(holder)

	_layout = VBoxContainer.new()
	_layout.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_layout.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_layout.minimum_size_changed.connect(_fit_card, CONNECT_DEFERRED)
	holder.add_child(_layout)

	var head: HBoxContainer = HBoxContainer.new()
	head.add_theme_constant_override("separation", UITheme.space(3))
	_layout.add_child(head)
	_icon = UIIcon.new(icon_name, "accent", 26)
	_icon.visible = icon_name != ""
	head.add_child(_icon)
	var titles: VBoxContainer = VBoxContainer.new()
	titles.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	titles.add_theme_constant_override("separation", 2)
	head.add_child(titles)
	_title_lbl = Label.new()
	_title_lbl.text = title_text
	_title_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_title_lbl.max_lines_visible = 2
	_title_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_title_lbl.tooltip_text = title_text
	_title_lbl.mouse_filter = Control.MOUSE_FILTER_PASS
	titles.add_child(_title_lbl)
	_sub_lbl = Label.new()
	_sub_lbl.text = subtitle_text
	_sub_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_sub_lbl.max_lines_visible = 2
	_sub_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_sub_lbl.tooltip_text = subtitle_text
	_sub_lbl.mouse_filter = Control.MOUSE_FILTER_PASS
	_sub_lbl.visible = subtitle_text != ""
	titles.add_child(_sub_lbl)
	_close_btn = UIButton.new("", "icon", "x")
	_close_btn.tooltip_text = "关闭 (Esc)"
	_close_btn.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	_close_btn.pressed.connect(close)
	head.add_child(_close_btn)

	_head_rule = ColorRect.new()
	_head_rule.custom_minimum_size = Vector2(0, 1)
	_layout.add_child(_head_rule)

	_body_scroll = ScrollContainer.new()
	_body_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_body_scroll.follow_focus = true
	_layout.add_child(_body_scroll)

	body = VBoxContainer.new()
	body.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	body.size_flags_vertical = Control.SIZE_EXPAND_FILL
	body.add_theme_constant_override("separation", UITheme.space(3))
	_body_scroll.add_child(body)

	footer = HFlowContainer.new()
	footer.alignment = FlowContainer.ALIGNMENT_END
	footer.visible = false
	_layout.add_child(footer)
	refresh_theme()


func _ready() -> void:
	_fit_card()


func _fit_card() -> void:
	if _layout == null or size.x <= 0.0 or size.y <= 0.0:
		return
	var tight: bool = _compact or size.y < UITheme.px(380)
	if tight != _tight:
		_tight = tight
		_refresh_spacing()
	var margin: float = minf(UITheme.px(16 if _tight else 24), minf(size.x, size.y) * 0.04)
	var available: Vector2 = (size - Vector2.ONE * margin * 2.0).floor()
	_body_scroll.custom_minimum_size.y = minf(UITheme.px(64), available.y * 0.15)
	var padding: Vector2 = card.get_theme_stylebox("panel").get_minimum_size()
	var chrome_minimum: Vector2 = _layout.get_combined_minimum_size() + padding
	var fit: Vector2 = (card_size * UITheme.scale()).max(chrome_minimum).min(available)
	card.size = fit
	card.position = ((size - card.size) * 0.5).floor()


func set_title(p_title: String, p_subtitle: String = "") -> void:
	title_text = p_title
	subtitle_text = p_subtitle
	_title_lbl.text = p_title
	_title_lbl.tooltip_text = p_title
	_sub_lbl.text = p_subtitle
	_sub_lbl.tooltip_text = p_subtitle
	_sub_lbl.visible = p_subtitle != ""


func add_footer_button(label: String, variant: String = "secondary", icon: String = "") -> UIButton:
	var btn: UIButton = UIButton.new(label, variant, icon)
	if _compact:
		btn.font_key = "font_size_hud"
	footer.add_child(btn)
	footer.visible = true
	return btn


func refresh_theme() -> void:
	if card == null:
		return
	_refresh_spacing()
	_backdrop.color = UITheme.col("overlay")
	_title_lbl.add_theme_font_override("font", UITheme.font("title", true))
	_title_lbl.add_theme_font_size_override("font_size", UITheme.fsize("font_size_base") + 6)
	_title_lbl.add_theme_color_override("font_color", UITheme.col("text_primary"))
	_sub_lbl.add_theme_font_size_override("font_size", UITheme.fsize("font_size_hud"))
	_sub_lbl.add_theme_color_override("font_color", UITheme.col("text_muted"))
	_head_rule.color = UITheme.col("border", 0.7)
	_fit_card()


func _refresh_spacing() -> void:
	_layout.add_theme_constant_override("separation", mini(UITheme.space(2), 10) if _tight else UITheme.space(4))
	footer.custom_minimum_size.y = UITheme.px(32 if _compact else 42)
	var action_gap: int = mini(UITheme.space(2), 10) if _tight else UITheme.space(2)
	footer.add_theme_constant_override("h_separation", action_gap)
	footer.add_theme_constant_override("v_separation", action_gap)
	var style: StyleBox = UITheme.style("modal")
	if _tight:
		style = UITheme.style_with("modal", {
			"pad_h": minf(UITheme.space(4), 24.0),
			"pad_v": minf(UITheme.space(3), 16.0),
		})
	card.add_theme_stylebox_override("panel", style)


func is_open() -> bool:
	return visible


func restore_focus_on_close(target: Control) -> void:
	if is_instance_valid(target):
		# The underlying page can replace the target during the close animation.
		closed.connect(_restore_focus.bind(weakref(target)), CONNECT_ONE_SHOT)


func _restore_focus(target_ref: WeakRef) -> void:
	var target: Control = target_ref.get_ref()
	if target == null or target.is_queued_for_deletion() or not target.is_visible_in_tree():
		return
	if target is BaseButton and target.disabled:
		return
	target.grab_focus()


func open() -> void:
	if visible:
		return
	visible = true
	move_to_front()
	_fit_card()
	call_deferred("_fit_card")
	grab_focus()
	var d: float = UITheme.dur("normal")
	if d > 0.0:
		modulate.a = 0.0
		card.pivot_offset = card.size * 0.5
		card.scale = Vector2(0.97, 0.97)
		_kill_tween()
		_tween = create_tween().set_parallel(true).set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
		_tween.tween_property(self, "modulate:a", 1.0, d)
		_tween.tween_property(card, "scale", Vector2.ONE, d)
	else:
		modulate.a = 1.0
		card.scale = Vector2.ONE
	opened.emit()


func close() -> void:
	if not visible:
		return
	var d: float = UITheme.dur("fast")
	_kill_tween()
	if d > 0.0:
		_tween = create_tween().set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_IN)
		_tween.tween_property(self, "modulate:a", 0.0, d)
		_tween.tween_callback(_finish_close)
	else:
		_finish_close()


func _finish_close() -> void:
	visible = false
	modulate.a = 1.0
	closed.emit()


func _kill_tween() -> void:
	if _tween != null and _tween.is_valid():
		_tween.kill()
	_tween = null


func _on_backdrop_input(event: InputEvent) -> void:
	if close_on_backdrop and event is InputEventMouseButton and event.pressed and event.button_index == MOUSE_BUTTON_LEFT:
		close()


func _unhandled_key_input(event: InputEvent) -> void:
	if visible and event is InputEventKey and event.pressed and event.keycode == KEY_ESCAPE:
		get_viewport().set_input_as_handled()
		close()
