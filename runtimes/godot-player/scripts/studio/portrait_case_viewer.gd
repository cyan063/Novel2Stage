extends UIModal

signal image_requested(case_id: String)

const MAX_ZOOM: float = 8.0

var _cases: Array = []
var _textures: Dictionary = {}
var _selected: int = -1
var _zoom: float = 1.0
var _pan: Vector2 = Vector2.ZERO
var _dragging: bool = false
var _light_background: bool = false
var _single_background: String = ""
var _sidebar: UIPanel
var _backdrop_btn: UIButton
var _list: ItemList
var _case_count: Label
var _canvas: Control
var _backdrop_rect: ColorRect
var _picture: TextureRect
var _image_message: UILabel
var _details: Label
var _zoom_label: Label
var _previous: UIButton
var _next: UIButton


func _init() -> void:
	super._init("定妆照案例", "", "image", Vector2(1480, 940))
	close_on_backdrop = false
	var split := HBoxContainer.new()
	split.size_flags_vertical = Control.SIZE_EXPAND_FILL
	split.add_theme_constant_override("separation", UITheme.space(3))
	body.add_child(split)

	var sidebar := UIPanel.new("inset", {"pad_h": float(UITheme.space(2)), "pad_v": float(UITheme.space(2))})
	_sidebar = sidebar
	_body_scroll.resized.connect(func() -> void:
		sidebar.custom_minimum_size.x = minf(UITheme.px(262), _body_scroll.size.x * 0.32)
	)
	split.add_child(sidebar)
	var case_column := VBoxContainer.new()
	case_column.add_theme_constant_override("separation", UITheme.space(1.5))
	sidebar.add_child(case_column)
	_case_count = UITheme.label("案例", "text_muted", "font_size_hud", true)
	case_column.add_child(_case_count)
	_list = ItemList.new()
	_list.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_list.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_list.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_list.item_selected.connect(_select_case)
	case_column.add_child(_list)

	var preview := VBoxContainer.new()
	preview.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	preview.add_theme_constant_override("separation", UITheme.space(2))
	split.add_child(preview)
	_details = UITheme.label("", "text_muted", "font_size_base")
	_details.clip_text = true
	_details.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	preview.add_child(_details)

	_canvas = Control.new()
	_canvas.clip_contents = true
	_canvas.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_canvas.mouse_filter = Control.MOUSE_FILTER_STOP
	_canvas.resized.connect(_layout_picture)
	_canvas.gui_input.connect(_on_canvas_input)
	preview.add_child(_canvas)
	_backdrop_rect = ColorRect.new()
	_backdrop_rect.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_canvas.add_child(_backdrop_rect)
	_backdrop_rect.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_picture = TextureRect.new()
	_picture.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	_picture.stretch_mode = TextureRect.STRETCH_SCALE
	_picture.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_canvas.add_child(_picture)
	_image_message = UILabel.new("", "text_muted")
	_image_message.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_image_message.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	_image_message.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_canvas.add_child(_image_message)
	_image_message.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

	var actions := HFlowContainer.new()
	actions.add_theme_constant_override("h_separation", UITheme.space(1))
	preview.add_child(actions)
	_previous = UIButton.new("上一张", "ghost", "chevron-left")
	_previous.pressed.connect(func() -> void: _select_case(_selected - 1))
	actions.add_child(_previous)
	_next = UIButton.new("下一张", "ghost", "chevron-right")
	_next.pressed.connect(func() -> void: _select_case(_selected + 1))
	actions.add_child(_next)
	var spacer := Control.new()
	spacer.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	actions.add_child(spacer)
	var backdrop_btn := UIButton.new("浅色底", "ghost")
	_backdrop_btn = backdrop_btn
	backdrop_btn.pressed.connect(func() -> void:
		_light_background = not _light_background
		backdrop_btn.text = "深色底" if _light_background else "浅色底"
		_refresh_backdrop()
	)
	actions.add_child(backdrop_btn)
	var shrink := UIButton.new("−", "secondary")
	shrink.tooltip_text = "缩小"
	shrink.pressed.connect(func() -> void: _change_zoom(1.0 / 1.2, _canvas.size * 0.5))
	actions.add_child(shrink)
	_zoom_label = UITheme.label("—", "text_muted", "font_size_hud")
	_zoom_label.custom_minimum_size.x = UITheme.px(52)
	_zoom_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_zoom_label.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	actions.add_child(_zoom_label)
	var grow := UIButton.new("+", "secondary")
	grow.tooltip_text = "放大"
	grow.pressed.connect(func() -> void: _change_zoom(1.2, _canvas.size * 0.5))
	actions.add_child(grow)
	var fit := UIButton.new("适应窗口", "ghost")
	fit.pressed.connect(_reset_zoom)
	actions.add_child(fit)
	var hint: Label = UITheme.label("滚轮缩放 · 按住拖拽 · 双击复位", "text_muted", "font_size_hud")
	hint.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	preview.add_child(hint)
	refresh_theme()


func begin_loading() -> void:
	_single_background = ""
	set_title("定妆照案例")
	_sidebar.show()
	_backdrop_btn.show()
	_previous.show()
	_next.show()
	_refresh_backdrop()
	_cases.clear()
	_list.clear()
	_case_count.text = "案例"
	_selected = -1
	_picture.texture = null
	_details.text = ""
	_image_message.text = "正在读取案例…"
	_update_navigation()
	open()


func open_image(title: String, texture: Texture2D, background: String) -> void:
	_single_background = background
	_selected = -1
	set_title(title)
	_sidebar.hide()
	_backdrop_btn.hide()
	_previous.hide()
	_next.hide()
	_picture.texture = texture
	var dimensions: Vector2 = texture.get_size()
	_details.text = "%d × %d" % [int(dimensions.x), int(dimensions.y)]
	_image_message.text = ""
	_refresh_backdrop()
	_reset_zoom()
	open()


func set_cases(cases: Array, wanted: String = "") -> void:
	_cases = cases.duplicate()
	_list.clear()
	_case_count.text = "%d 张案例" % cases.size()
	var start: int = 0
	for i in range(_cases.size()):
		var item: Dictionary = _cases[i]
		var case_id: String = str(item["id"])
		var title: String = str(item.get("title", "定妆照"))
		var stamp: String = _case_time(str(item.get("created_at", "")))
		var label: String = str(item.get("model", "")).get_file() if item.get("source") == "reference" else title
		if item.get("source") != "reference" and not stamp.is_empty():
			label += "  ·  " + stamp
		_list.add_item(label)
		_list.set_item_tooltip(i, "%s · %s %s" % [title, str(item.get("model", "")), stamp])
		if case_id == wanted:
			start = i
	if _cases.is_empty():
		_image_message.text = "还没有案例。试生一张定妆照后，就能在这里回看。"
		return
	_select_case(start)


func _case_time(utc: String) -> String:
	if utc.length() < 19:
		return ""
	var bias: int = int(Time.get_time_zone_from_system().get("bias", 0))
	var local: int = Time.get_unix_time_from_datetime_string(utc.substr(0, 19)) + bias * 60
	return Time.get_datetime_string_from_unix_time(local, true).substr(5, 11)


func show_error(message: String) -> void:
	_image_message.text = message


func active_case_id() -> String:
	return str(_cases[_selected]["id"]) if _selected >= 0 else ""


func _select_case(index: int) -> void:
	if index < 0 or index >= _cases.size():
		return
	_selected = index
	_list.select(index)
	_list.ensure_current_is_visible()
	var item: Dictionary = _cases[index]
	var info: PackedStringArray = [str(item.get("title", "定妆照")), str(item.get("model", ""))]
	if item.get("height_cm") != null:
		info.append("%d cm" % int(item["height_cm"]))
	if item.get("width") != null and item.get("height") != null:
		info.append("%d × %d" % [int(item["width"]), int(item["height"])])
	_details.text = "  ·  ".join(info)
	var case_id: String = active_case_id()
	var cached: Texture2D = _textures.get(case_id)
	_picture.texture = cached
	_image_message.text = "" if cached != null else "正在打开原图…"
	_reset_zoom()
	_update_navigation()
	if cached == null:
		image_requested.emit(case_id)


func set_case_image(case_id: String, texture: Texture2D) -> void:
	if texture != null and case_id != "current":
		_textures.erase(case_id)
		_textures[case_id] = texture
		if _textures.size() > 4:
			_textures.erase(_textures.keys()[0])
	if case_id == active_case_id():
		_picture.texture = texture
		_image_message.text = "" if texture != null else "图片加载失败，可重新选择这个案例。"
		_reset_zoom()


func _update_navigation() -> void:
	_previous.disabled = _selected <= 0
	_next.disabled = _selected < 0 or _selected >= _cases.size() - 1


func _refresh_backdrop() -> void:
	var mode := _single_background if _single_background != "" else ("light" if _light_background else "dark")
	_backdrop_rect.color = UITheme.preview_backdrop(mode)
	var on_theme_surface := mode == "panel" or (mode == "light") == UITheme.is_light
	_image_message.color_key = "text_muted" if on_theme_surface else "bg_primary"
	_image_message.refresh_theme()


func _reset_zoom() -> void:
	_zoom = 1.0
	_pan = Vector2.ZERO
	_dragging = false
	_layout_picture()


func _change_zoom(factor: float, at: Vector2) -> void:
	if _picture.texture == null:
		return
	var old_zoom: float = _zoom
	_zoom = clampf(_zoom * factor, 1.0, MAX_ZOOM)
	var anchor: Vector2 = at - _canvas.size * 0.5
	_pan = anchor + (_pan - anchor) * (_zoom / old_zoom)
	_layout_picture()


func _layout_picture() -> void:
	if _picture == null:
		return
	if _picture.texture == null:
		_zoom_label.text = "—"
		return
	var source: Vector2 = _picture.texture.get_size()
	var scale_factor: float = minf(_canvas.size.x / source.x, _canvas.size.y / source.y) * _zoom
	var target: Vector2 = source * scale_factor
	var bounds: Vector2 = ((target - _canvas.size) * 0.5).max(Vector2.ZERO)
	_pan = _pan.clamp(-bounds, bounds)
	_picture.size = target
	_picture.position = (_canvas.size - target) * 0.5 + _pan
	_zoom_label.text = "%d%%" % maxi(1, roundi(scale_factor * 100.0))
	_canvas.mouse_default_cursor_shape = Control.CURSOR_DRAG if _zoom > 1.0 else Control.CURSOR_ARROW


func _on_canvas_input(event: InputEvent) -> void:
	if event is InputEventMouseButton:
		if event.button_index in [MOUSE_BUTTON_WHEEL_UP, MOUSE_BUTTON_WHEEL_DOWN] and event.pressed:
			_change_zoom(1.2 if event.button_index == MOUSE_BUTTON_WHEEL_UP else 1.0 / 1.2, event.position)
			_canvas.accept_event()
		elif event.button_index == MOUSE_BUTTON_LEFT:
			if event.double_click:
				_reset_zoom()
			else:
				_dragging = event.pressed and _zoom > 1.0
			_canvas.accept_event()
	elif event is InputEventMouseMotion and _dragging:
		_pan += event.relative
		_layout_picture()
		_canvas.accept_event()


func refresh_theme() -> void:
	super.refresh_theme()
	if _list != null:
		_list.add_theme_font_override("font", UITheme.font("body"))
		_list.add_theme_font_size_override("font_size", UITheme.fsize("font_size_hud"))
		_list.add_theme_constant_override("v_separation", UITheme.px(18))
		_list.add_theme_stylebox_override("panel", UITheme.style("panel.plain"))
		_list.add_theme_stylebox_override("selected", UITheme.style_with("panel.plain", {"bg": UITheme.col("accent", 0.18)}))
		_list.add_theme_stylebox_override("selected_focus", UITheme.style_with("panel.plain", {"bg": UITheme.col("accent", 0.18)}))
		_refresh_backdrop()
