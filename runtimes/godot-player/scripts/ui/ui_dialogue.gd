class_name UIDialogue
extends Control
## 主题化对话框：对话面板 + 说话人名牌 + 正文 + 继续提示（设计文档 6.9.11，P1）。
##
## 形态由 `layout` 令牌决定：
##   name_plate_style: side（面板内左栏）/ attached / inline / floating / none
##   dialogue_align:   left / center
##   dialogue_max_width, continue_indicator: none / arrow / dot / seal
## 左栏模式下旁白保留空栏，与对白共用正文起点。内心独白（thought）使用括号包裹。

signal hud_layout_changed

const DESIGN_SIZE: Vector2 = Vector2(1920, 1080)
const MIN_HEIGHT_RATIO := 0.15
const DEFAULT_HEIGHT_RATIO := 0.17
const MAX_HEIGHT_RATIO := 0.32

var panel: PanelContainer
var body: RichTextLabel
var name_plate: PanelContainer
var name_lbl: Label
var hint_row: HBoxContainer
var hint_icon: UIIcon
var hint_lbl: Label
var hud_slot: HBoxContainer
var _content: VBoxContainer
var _inline_name: Label
var _text_row: HBoxContainer
var _side_name_column: VBoxContainer
var _side_name: Label
var _side_rule: Control
var _side_divider: ColorRect
var _kind: String = "dialogue"
var _accent: Color = Color.WHITE
var _show_hint: bool = true
var _pulse: float = 0.0
var _seal_lbl: Label
var _top_spacer: Control
var height_ratio := DEFAULT_HEIGHT_RATIO:
	set(value):
		height_ratio = value
		_relayout()
var reading_scale: float = 1.0
var _reading_family: String = ""
var _reading_color: String = ""
var line_spacing_px: int = 6
var is_read_line: bool = false
var tint_read_enabled: bool = true


func _init() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	add_to_group(UITheme.GROUP)
	_build()


func _build() -> void:
	panel = PanelContainer.new()
	panel.mouse_filter = Control.MOUSE_FILTER_IGNORE
	panel.clip_contents = true
	add_child(panel)

	_content = VBoxContainer.new()
	_content.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_content.add_theme_constant_override("separation", UITheme.space(2))
	panel.add_child(_content)

	_top_spacer = Control.new()
	_top_spacer.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_content.add_child(_top_spacer)

	_inline_name = Label.new()
	_inline_name.visible = false
	_inline_name.max_lines_visible = 1
	_inline_name.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_inline_name.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_content.add_child(_inline_name)

	_text_row = HBoxContainer.new()
	_text_row.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_text_row.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_content.add_child(_text_row)

	_side_name_column = VBoxContainer.new()
	_side_name_column.alignment = BoxContainer.ALIGNMENT_CENTER
	_side_name_column.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_text_row.add_child(_side_name_column)

	_side_name = Label.new()
	_side_name.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_side_name.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_side_name.max_lines_visible = 3
	_side_name.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_side_name.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_side_name_column.add_child(_side_name)

	_side_rule = Control.new()
	_side_rule.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_side_rule.draw.connect(_draw_side_rule)
	_side_name_column.add_child(_side_rule)

	_side_divider = ColorRect.new()
	_side_divider.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_text_row.add_child(_side_divider)

	body = RichTextLabel.new()
	body.bbcode_enabled = true
	body.visible_characters_behavior = TextServer.VC_CHARS_AFTER_SHAPING
	body.fit_content = false
	body.scroll_active = true
	body.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	body.mouse_filter = Control.MOUSE_FILTER_PASS
	body.add_theme_stylebox_override("normal", StyleBoxEmpty.new())
	_text_row.add_child(body)

	hint_row = HBoxContainer.new()
	hint_row.mouse_filter = Control.MOUSE_FILTER_IGNORE
	hint_row.add_theme_constant_override("separation", UITheme.space(2))
	_content.add_child(hint_row)
	hint_row.minimum_size_changed.connect(_relayout, CONNECT_DEFERRED)

	hint_icon = UIIcon.new("chevron-down", "accent", 16)
	hint_row.add_child(hint_icon)
	_seal_lbl = Label.new()
	_seal_lbl.text = "印"
	_seal_lbl.visible = false
	_seal_lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
	hint_row.add_child(_seal_lbl)
	hint_lbl = Label.new()
	hint_lbl.text = "点击或按空格继续"
	hint_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	hint_lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
	hint_row.add_child(hint_lbl)

	hud_slot = HBoxContainer.new()
	hud_slot.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	hud_slot.mouse_filter = Control.MOUSE_FILTER_IGNORE
	hud_slot.add_theme_constant_override("separation", UITheme.space(1))
	hint_row.add_child(hud_slot)

	name_plate = PanelContainer.new()
	name_plate.mouse_filter = Control.MOUSE_FILTER_IGNORE
	name_plate.clip_contents = true
	name_lbl = Label.new()
	name_lbl.max_lines_visible = 1
	name_lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
	name_plate.add_child(name_lbl)
	add_child(name_plate)

	resized.connect(_relayout)
	refresh_theme()


func _process(delta: float) -> void:
	if not visible or not _show_hint:
		return
	_pulse += delta
	var wave: float = 0.55 + 0.45 * abs(sin(_pulse * 3.0))
	if UITheme.reduce_motion:
		wave = 1.0
	hint_icon.modulate.a = wave
	_seal_lbl.modulate.a = wave
	hint_lbl.modulate.a = 0.55 + 0.25 * wave
	if str(UITheme.lay("continue_indicator")) == "arrow" and not UITheme.reduce_motion:
		hint_icon.position.y = sin(_pulse * 3.0) * 2.0


func set_typing(is_typing: bool) -> void:
	_show_hint = not is_typing
	if is_typing:
		hint_icon.modulate.a = 0.2
		_seal_lbl.modulate.a = 0.2
		hint_lbl.modulate.a = 0.2


func set_hint_visible(on: bool) -> void:
	hint_row.visible = true
	hint_lbl.visible = on and str(UITheme.lay("continue_indicator")) != "none"


## 切换当前内容类型与说话人。kind: dialogue / narration / thought
func present(kind: String, speaker: String, accent: Color) -> void:
	_kind = kind
	_accent = accent
	name_lbl.text = speaker
	_side_name.text = speaker
	_apply_styles()
	_relayout()
	_relayout.call_deferred()


func refresh_theme() -> void:
	_apply_styles()
	_relayout()


func _apply_styles() -> void:
	if panel == null:
		return
	var np_style: String = str(UITheme.lay("name_plate_style"))
	var show_name: bool = _kind != "narration" and name_lbl.text != ""
	var extra: Dictionary = {}
	if _kind == "narration":
		extra = {"bw_left": maxi(3, UITheme.px(4)), "bw_top": 1, "bw_right": 1, "bw_bottom": 1}
	panel.add_theme_stylebox_override("panel", UITheme.style_with("dialogue", extra))
	_update_body_color()
	body.add_theme_font_override("normal_font", UITheme.reading_font("body", false, _reading_family))
	body.add_theme_font_override("bold_font", UITheme.reading_font("body", true, _reading_family))
	apply_reading_metrics(reading_scale, line_spacing_px)

	name_plate.add_theme_stylebox_override("panel", UITheme.style_with("nameplate", {
		"border": Color(_accent.r, _accent.g, _accent.b, 0.9),
	}))
	var name_color: Color = Color.from_string(_reading_color, _accent)
	var name_font: Font = UITheme.reading_font("name", true, _reading_family)
	name_lbl.add_theme_color_override("font_color", name_color)
	name_lbl.add_theme_font_override("font", name_font)
	_inline_name.add_theme_color_override("font_color", name_color)
	_inline_name.add_theme_font_override("font", name_font)
	_inline_name.text = name_lbl.text if show_name else ""
	_inline_name.visible = np_style == "inline"
	name_plate.visible = show_name and np_style in ["attached", "floating"]
	_top_spacer.visible = np_style == "attached"
	_side_name_column.visible = np_style == "side"
	_side_name.visible = show_name
	_side_rule.visible = show_name
	_side_divider.visible = _side_name_column.visible
	_side_name.add_theme_font_override("font", name_font)
	var side_color: Color = _accent.lerp(UITheme.dialogue_text_color(""), 0.45 if UITheme.is_light else 0.1)
	_side_name.add_theme_color_override("font_color", Color.from_string(_reading_color, side_color))
	_side_name_column.add_theme_constant_override("separation", UITheme.px(6))
	_side_rule.custom_minimum_size.y = UITheme.px(12)
	_side_rule.queue_redraw()
	_side_divider.custom_minimum_size.x = UITheme.px(1)
	_side_divider.color = Color(_accent, 0.28 if show_name else 0.0)
	_text_row.add_theme_constant_override("separation", UITheme.px(28))

	var indicator: String = str(UITheme.lay("continue_indicator"))
	hint_icon.visible = indicator == "arrow" or indicator == "dot"
	hint_icon.icon_name = "chevron-down" if indicator == "arrow" else "circle"
	if indicator == "dot":
		hint_icon.icon_name = "more-horizontal"
	hint_icon.tone = "accent"
	hint_icon.icon_size = UITheme.px(16)
	_seal_lbl.visible = indicator == "seal"
	_seal_lbl.add_theme_font_override("font", UITheme.font("title", true))
	_seal_lbl.add_theme_font_size_override("font_size", UITheme.fsize("font_size_hud"))
	_seal_lbl.add_theme_color_override("font_color", Color.WHITE)
	_seal_lbl.add_theme_stylebox_override("normal", UITheme.style_with("chip.danger", {
		"bg": UITheme.col("seal"), "border": UITheme.col("seal"), "radius": 3.0,
		"pad_h": 6.0, "pad_v": 1.0,
	}))
	hint_lbl.add_theme_font_override("font", UITheme.font("body"))
	hint_lbl.add_theme_font_size_override("font_size", UITheme.fsize("font_size_hud"))
	hint_lbl.add_theme_color_override("font_color", UITheme.col("text_muted"))
	hint_lbl.visible = indicator != "none"


func _draw_side_rule() -> void:
	var mid: Vector2 = _side_rule.size * 0.5
	var tip: float = UITheme.px(4)
	var gap: float = UITheme.px(10)
	var reach: float = UITheme.px(31)
	var ink: Color = _side_name.get_theme_color("font_color")
	var line_ink: Color = Color(ink, 0.45)
	_side_rule.draw_line(mid - Vector2(reach, 0), mid - Vector2(gap, 0), line_ink)
	_side_rule.draw_line(mid + Vector2(gap, 0), mid + Vector2(reach, 0), line_ink)
	_side_rule.draw_colored_polygon(PackedVector2Array([
		mid + Vector2(-tip, 0), mid + Vector2(0, -tip),
		mid + Vector2(tip, 0), mid + Vector2(0, tip),
	]), Color(ink, 0.8))


func format_body(raw_bbcode: String) -> String:
	var out: String = raw_bbcode
	if _kind == "thought":
		out = "（" + out + "）"
	if str(UITheme.lay("dialogue_align")) == "center":
		out = "[center]" + out + "[/center]"
	return out


func set_text(raw_bbcode: String) -> void:
	body.text = format_body(raw_bbcode)
	body.scroll_to_line(0)


func can_fit_narration(text: String) -> bool:
	# After full-screen narration the next page is measured before the dialogue box returns.
	if not body.is_inside_tree() or body.size.x <= 0 or body.size.y <= 0:
		return false
	var font := body.get_theme_font("normal_font")
	var font_size := body.get_theme_font_size("normal_font_size")
	var wraps := TextServer.BREAK_MANDATORY | TextServer.BREAK_WORD_BOUND | TextServer.BREAK_ADAPTIVE
	var height := font.get_multiline_string_size(text, HORIZONTAL_ALIGNMENT_LEFT, body.size.x, font_size, -1, wraps).y
	var lines := maxi(1, roundi(height / font.get_height(font_size)))
	return height + (lines - 1) * body.get_theme_constant("line_separation") <= body.size.y


func _relayout() -> void:
	if panel == null:
		return
	var view: Vector2 = size
	if view.x < 8.0 and get_parent() is Control:
		view = (get_parent() as Control).size
	if view.x < 8.0 or view.y < 8.0:
		return
	var max_w: float = float(UITheme.lay("dialogue_max_width"))
	var scale_x: float = view.x / DESIGN_SIZE.x
	var panel_w: float = minf(view.x * 0.924, max_w * scale_x)
	var np_style := str(UITheme.lay("name_plate_style"))
	var name_row_height := 0.0
	if np_style in ["inline", "attached"]:
		var name_font := name_lbl.get_theme_font("font")
		name_row_height = name_font.get_height(name_lbl.get_theme_font_size("font_size"))
		if np_style == "attached":
			var plate_padding := name_plate.get_theme_stylebox("panel").get_minimum_size().y
			name_row_height = ceilf((name_row_height + plate_padding) * 0.45)
			_top_spacer.custom_minimum_size.y = name_row_height
	var panel_h := maxf(view.y * height_ratio, _minimum_panel_height(name_row_height))
	var hint_width: float = hint_lbl.get_theme_font("font").get_string_size(
		hint_lbl.text, HORIZONTAL_ALIGNMENT_LEFT, -1, hint_lbl.get_theme_font_size("font_size")
	).x
	hint_lbl.custom_minimum_size.x = minf(ceilf(hint_width), floorf(panel_w * 0.28))
	var left: float = (view.x - panel_w) * 0.5
	if _side_name_column.visible:
		_side_name_column.custom_minimum_size.x = minf(UITheme.px(222), panel_w * 0.26)
		if _side_name.visible:
			_fit_side_name(panel_h)
	# A container normally grows to its children's minimum size when a name wraps.
	panel.custom_maximum_size = Vector2(panel_w, panel_h)
	panel.size = panel.custom_maximum_size
	var top: float = view.y * 0.968 - panel.size.y
	panel.position = Vector2(left, top)

	var plate_inset := UITheme.px(24 if np_style == "floating" else 28)
	name_plate.custom_maximum_size.x = maxf(1.0, panel_w - plate_inset)
	name_plate.reset_size()
	if np_style == "floating":
		name_plate.position = Vector2(left + plate_inset, top - name_plate.size.y - UITheme.px(10))
	else:
		name_plate.position = Vector2(left + plate_inset, top - name_plate.size.y * 0.55)
	hud_layout_changed.emit()


func _minimum_panel_height(name_row_height: float) -> float:
	# Keep two complete reading lines usable in small windows, including the
	# selected line spacing. Only theme and font metrics enter this budget.
	var gap := _content.get_theme_constant("separation")
	var body_font := body.get_theme_font("normal_font")
	var body_line := body_font.get_height(body.get_theme_font_size("normal_font_size")) + line_spacing_px
	var hud_font := hint_lbl.get_theme_font("font")
	var hud_line := maxf(hud_font.get_height(hint_lbl.get_theme_font_size("font_size")), UITheme.px(UITheme.num("icon_size")))
	var padding := panel.get_theme_stylebox("panel").get_minimum_size().y
	var height := padding + 2 * body_line + gap + hud_line + UITheme.style("button.ghost").get_minimum_size().y
	if name_row_height > 0:
		height += name_row_height + gap
	return ceilf(height)


func _fit_side_name(panel_height: float) -> void:
	var width: float = _side_name_column.custom_minimum_size.x
	var available_height: float = (
		panel_height - panel.get_theme_stylebox("panel").get_minimum_size().y
		- hint_row.get_combined_minimum_size().y - _content.get_theme_constant("separation")
		- _side_rule.custom_minimum_size.y - _side_name_column.get_theme_constant("separation")
		- 2 * _side_name.get_theme_constant("line_spacing") - 1
	)
	var font: Font = _side_name.get_theme_font("font")
	var base_size := name_lbl.get_theme_font_size("font_size")
	var font_size: int = maxi(14, roundi(base_size * 1.35))
	var single_line := font.get_string_size(_side_name.text, HORIZONTAL_ALIGNMENT_CENTER, -1, base_size).x <= width
	var lines := 1 if single_line else 3
	var break_flags: int = TextServer.BREAK_MANDATORY | TextServer.BREAK_WORD_BOUND | TextServer.BREAK_ADAPTIVE
	while font_size > 14:
		var text_height: float = font.get_multiline_string_size(
			_side_name.text, HORIZONTAL_ALIGNMENT_CENTER, width, font_size, -1, break_flags
		).y
		if text_height <= minf(available_height, font.get_height(font_size) * lines):
			break
		font_size -= 1
	_side_name.max_lines_visible = clampi(floori(available_height / font.get_height(font_size)), 1, 3)
	_side_name.add_theme_font_size_override("font_size", font_size)


func set_reading_font(family: String, color: String) -> void:
	if family == _reading_family and color == _reading_color:
		return
	_reading_family = family
	_reading_color = color
	refresh_theme()


func apply_reading_metrics(scale_val: float, line_sep: int) -> void:
	var metrics_changed := not is_equal_approx(scale_val, reading_scale) or line_sep != line_spacing_px
	reading_scale = clampf(scale_val, 0.80, 1.40)
	line_spacing_px = clampi(line_sep, 0, 24)
	if body == null:
		return
	var fs: int = maxi(14, roundi(UITheme.reading_fsize("font_size_dialogue") * reading_scale))
	var nfs: int = maxi(13, roundi(UITheme.reading_fsize("font_size_name") * reading_scale))
	body.add_theme_font_size_override("normal_font_size", fs)
	body.add_theme_font_size_override("bold_font_size", fs)
	body.add_theme_constant_override("line_separation", line_spacing_px)
	if name_lbl != null:
		name_lbl.add_theme_font_size_override("font_size", nfs)
	if _inline_name != null:
		_inline_name.add_theme_font_size_override("font_size", nfs)
	name_plate.reset_size()
	if metrics_changed:
		_relayout.call_deferred()


func set_read_state(read_already: bool, enable_tint: bool = true) -> void:
	is_read_line = read_already
	tint_read_enabled = enable_tint
	_update_body_color()


func _update_body_color() -> void:
	if body == null:
		return
	var base_color: Color = UITheme.dialogue_text_color(_reading_color)
	var txt_col: Color = base_color
	if _kind == "thought" and _reading_color == "":
		txt_col = txt_col.lerp(UITheme.col("text_muted"), 0.35)
	if is_read_line and tint_read_enabled:
		txt_col = UITheme.col("accent").lerp(base_color, 0.32) if not UITheme.is_light else UITheme.col("accent").darkened(0.15)
	body.add_theme_color_override("default_color", txt_col)
	if hint_lbl != null:
		hint_lbl.text = "已读 · 点击或按空格继续" if (is_read_line and tint_read_enabled) else "点击或按空格继续"
