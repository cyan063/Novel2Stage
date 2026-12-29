extends UIModal

signal action_requested(action: String, marks: Dictionary)

class PortraitPane extends Control:
	signal head_selected(head: Vector2)

	var texture: Texture2D
	var marks: Dictionary = {}
	var editable: bool = false
	var _drag_start: float = -1.0
	var _drag_end: float = -1.0

	func _init() -> void:
		size_flags_horizontal = Control.SIZE_EXPAND_FILL
		size_flags_vertical = Control.SIZE_EXPAND_FILL
		mouse_filter = Control.MOUSE_FILTER_STOP

	func show_portrait(image: Texture2D, values: Dictionary) -> void:
		texture = image
		marks = values
		queue_redraw()

	func set_editable(enabled: bool) -> void:
		editable = enabled
		mouse_default_cursor_shape = Control.CURSOR_CROSS if editable else Control.CURSOR_ARROW
		if not editable and _drag_start >= 0.0:
			_drag_start = -1.0
			queue_redraw()

	func image_rect() -> Rect2:
		var raw: Vector2 = texture.get_size()
		var fit: float = minf(size.x / raw.x, size.y / raw.y)
		var scaled: Vector2 = raw * fit
		return Rect2((size - scaled) * 0.5, scaled)

	func _draw() -> void:
		draw_rect(Rect2(Vector2.ZERO, size), UITheme.col("bg_elevated"))
		if texture == null or size.x <= 0 or size.y <= 0:
			return
		var rect: Rect2 = image_rect()
		draw_texture_rect(texture, rect, false)
		var head: Vector2
		if _drag_start >= 0.0:
			head = Vector2(minf(_drag_start, _drag_end), maxf(_drag_start, _drag_end))
		elif marks.has("crown") and marks.has("chin"):
			head = Vector2(float(marks["crown"]), float(marks["chin"]))
		else:
			return
		var crown: float = rect.position.y + head.x * rect.size.y
		var chin: float = rect.position.y + head.y * rect.size.y
		var accent: Color = UITheme.col("accent")
		if editable:
			var tint: Color = accent
			tint.a = 0.16
			draw_rect(Rect2(rect.position.x, crown, rect.size.x, chin - crown), tint)
		draw_line(Vector2(rect.position.x, crown), Vector2(rect.end.x, crown), accent, 1.5)
		draw_line(Vector2(rect.position.x, chin), Vector2(rect.end.x, chin), accent, 1.5)

	func _gui_input(event: InputEvent) -> void:
		if not editable or texture == null:
			return
		if not (event is InputEventMouseButton or event is InputEventMouseMotion):
			return
		var rect: Rect2 = image_rect()
		if rect.size.y <= 0.0:
			return
		var y: float = clampf((event.position.y - rect.position.y) / rect.size.y, 0.0, 1.0)
		if event is InputEventMouseMotion:
			if _drag_start >= 0.0:
				_drag_end = y
				queue_redraw()
				accept_event()
			return
		if event.button_index != MOUSE_BUTTON_LEFT:
			return
		if event.pressed:
			if rect.has_point(event.position):
				_drag_start = y
				_drag_end = y
				queue_redraw()
				accept_event()
		elif _drag_start >= 0.0:
			var head := Vector2(minf(_drag_start, y), maxf(_drag_start, y))
			_drag_start = -1.0
			queue_redraw()
			accept_event()
			if head.y - head.x > 0.02:
				head_selected.emit(head)


var _source: Texture2D
var _source_marks: Dictionary
var _reference: Dictionary
var _result: Texture2D
var _reference_pane: PortraitPane
var _source_pane: PortraitPane
var _source_label: Label
var _status: Label
var _preview_btn: UIButton
var _adopt_btn: UIButton
var _reference_btn: UIButton
var _edit_btn: UIButton
var _can_adopt: bool
var _can_set_reference: bool
var _busy: bool = false


func _init(texture: Texture2D, scope: Dictionary) -> void:
	super._init("定妆照构图校准", "", "image", Vector2(960, 720))
	_source = texture
	var saved: Dictionary = scope.get("marks", {})
	_source_marks = {"crown": saved["crown"], "chin": saved["chin"]} if (
		saved.has("crown") and saved.has("chin")
	) else {}
	_reference = scope.get("reference", {})
	_can_adopt = bool(scope.get("can_adopt", false))
	_can_set_reference = bool(scope.get("can_set_reference", false))
	var panels := HBoxContainer.new()
	panels.size_flags_vertical = Control.SIZE_EXPAND_FILL
	panels.add_theme_constant_override("separation", UITheme.space(3))
	body.add_child(panels)
	var left := VBoxContainer.new()
	left.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	panels.add_child(left)
	left.visible = not _reference.is_empty()
	var reference_title: String = str(_reference.get("name", _reference.get("character", "")))
	var reference_label: Label = UITheme.label(
		"项目构图参考" if reference_title.is_empty() else "项目构图参考 · " + reference_title,
		"text_primary", "font_size_hud"
	)
	reference_label.clip_text = true
	left.add_child(reference_label)
	_reference_pane = PortraitPane.new()
	left.add_child(_reference_pane)
	var right := VBoxContainer.new()
	right.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	panels.add_child(right)
	_source_label = UITheme.label("待校准立绘", "text_primary", "font_size_hud")
	_source_label.clip_text = true
	right.add_child(_source_label)
	_source_pane = PortraitPane.new()
	right.add_child(_source_pane)
	_source_pane.head_selected.connect(_select_head)
	_source_pane.show_portrait(_source, _source_marks)
	_status = UITheme.label("从头顶拖到下巴，选中完整头部。", "text_muted", "font_size_hud")
	_status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	body.add_child(_status)
	_edit_btn = add_footer_button("重选头部", "ghost", "edit")
	_edit_btn.pressed.connect(_reset_preview)
	_reference_btn = add_footer_button("设为项目构图参考", "secondary", "image")
	_reference_btn.pressed.connect(_request.bind("reference"))
	_preview_btn = add_footer_button("预览校准", "secondary", "image")
	_preview_btn.pressed.connect(_request.bind("preview"))
	_adopt_btn = add_footer_button("校准并选用", "primary", "check")
	_adopt_btn.pressed.connect(_request.bind("adopt"))
	_sync()


func set_reference_image(texture: Texture2D) -> void:
	_reference_pane.show_portrait(texture, _reference.get("marks", {}))


func set_busy(busy: bool, text: String) -> void:
	_busy = busy
	_status.text = text
	_sync()


func show_result(texture: Texture2D, marks: Dictionary) -> void:
	_result = texture
	_source_label.text = "校准预览"
	_source_pane.show_portrait(_result, marks)
	set_busy(false, "已对齐头部大小，并按角色身高放置。")


func _select_head(head: Vector2) -> void:
	_source_marks = {"crown": head.x, "chin": head.y}
	_source_pane.show_portrait(_source, _source_marks)
	if _reference.is_empty():
		set_busy(false, "头部已选中，可以设为项目构图参考。")
	else:
		_request("preview")


func _reset_preview() -> void:
	_result = null
	_source_label.text = "待校准立绘"
	_source_pane.show_portrait(_source, _source_marks)
	set_busy(false, "从头顶拖到下巴，选中完整头部。")


func _request(action: String) -> void:
	action_requested.emit(action, _source_marks.duplicate())


func _sync() -> void:
	var complete: bool = not _source_marks.is_empty()
	var previewing: bool = _result != null
	_source_pane.set_editable(not _busy and not previewing)
	_edit_btn.visible = previewing
	_edit_btn.disabled = _busy
	_reference_btn.visible = _can_set_reference
	_reference_btn.disabled = _busy or not complete
	_preview_btn.visible = not _reference.is_empty() and complete and not _busy and not previewing
	_adopt_btn.visible = _can_adopt and previewing
	_adopt_btn.disabled = _busy
