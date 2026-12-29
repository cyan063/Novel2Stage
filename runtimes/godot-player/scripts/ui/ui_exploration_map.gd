extends Control
## Shared map artwork and marker layout for playback and Studio.

signal position_chosen(point: Vector2)

var _art: Texture2D
var _pins: Array[Control] = []
var _points: Array[Vector2] = []
var _playback: bool
var _layout_pending := false
var art_tint: Color = Color.WHITE:
	set(value):
		art_tint = value
		queue_redraw()


func _init(art: Texture2D, available: Vector2, playback: bool = false) -> void:
	_art = art
	_playback = playback
	fit(available)
	size_flags_horizontal = Control.SIZE_SHRINK_CENTER
	resized.connect(_layout_pins)


func fit(available: Vector2) -> void:
	if available.x <= 0 or available.y <= 0:
		return
	var image_size: Vector2 = _art.get_size()
	var scale_to_fit: float = minf(available.x / image_size.x, available.y / image_size.y)
	custom_minimum_size = image_size * scale_to_fit


func add_pin(point: Vector2, pin: Control) -> void:
	_points.append(point.clamp(Vector2.ZERO, Vector2.ONE))
	_pins.append(pin)
	if _playback:
		var frame := ScrollContainer.new()
		frame.name = "PinViewport"
		frame.follow_focus = true
		frame.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_SHOW_NEVER
		frame.add_theme_stylebox_override("panel", StyleBoxEmpty.new())
		frame.mouse_filter = Control.MOUSE_FILTER_PASS
		frame.sort_children.connect(keep_focus_visible.bind(frame), CONNECT_DEFERRED)
		add_child(frame, true)
		frame.add_child(pin)
	else:
		add_child(pin)
	pin.minimum_size_changed.connect(_queue_layout)
	_queue_layout()


func _queue_layout() -> void:
	if not _layout_pending:
		_layout_pending = true
		_layout_pins.call_deferred()


func clear_pins() -> void:
	for pin in _pins:
		pin.minimum_size_changed.disconnect(_queue_layout)
		var frame := _pin_frame(pin)
		remove_child(frame)
		frame.queue_free()
	_pins.clear()
	_points.clear()
	queue_redraw()


func _gui_input(event: InputEvent) -> void:
	if event is InputEventMouseButton and event.pressed and event.button_index == MOUSE_BUTTON_LEFT:
		if size.x > 0 and size.y > 0:
			position_chosen.emit(event.position / size)


func _draw() -> void:
	if _playback:
		draw_style_box(UITheme.style("map.frame"), Rect2(Vector2.ZERO, size).grow(UITheme.px(2)))
	draw_texture_rect(_art, Rect2(Vector2.ZERO, size), false, art_tint)
	for i in range(_pins.size()):
		var anchor: Vector2 = _points[i] * size
		var pending: bool = not _playback or bool(_pins[i].get_meta("map_pending", false))
		var pin := _pin_frame(_pins[i])
		var end := anchor.clamp(pin.position, pin.position + pin.size)
		var ink := UITheme.text_color("map.visit")
		var rim := UITheme.text_color("map.landmark")
		var radius: float = UITheme.px(5 if pending else 4)
		draw_line(anchor, end, ink, UITheme.px(3), true)
		draw_line(anchor, end, rim, UITheme.px(1), true)
		draw_circle(anchor, radius + UITheme.px(1), ink, true, -1, true)
		draw_circle(anchor, radius, rim, true, -1, true)
		draw_circle(anchor, radius * 0.55, UITheme.col("accent") if pending else ink, true, -1, true)


func _layout_pins() -> void:
	_layout_pending = false
	var placed: Array[Rect2] = []
	for i in range(_pins.size()):
		var pin: Control = _pins[i]
		var extent: Vector2 = pin.get_combined_minimum_size()
		var frame := _pin_frame(pin)
		if _playback:
			var scroll := frame as ScrollContainer
			var crowded := size.y > 0 and extent.y > size.y
			scroll.clip_contents = crowded
			var gutter := scroll.get_v_scroll_bar().get_combined_minimum_size().x if crowded else 0.0
			if size.x > gutter:
				for marker: Control in pin.get_children():
					if marker.has_meta("map_preferred_width"):
						marker.custom_minimum_size.x = minf(marker.get_meta("map_preferred_width"), size.x - gutter)
				extent = pin.get_combined_minimum_size()
				extent.x = minf(size.x, extent.x + gutter)
			if crowded:
				extent.y = size.y
		var anchor: Vector2 = _points[i] * size
		frame.position = _pin_position(anchor, extent, placed)
		frame.size = extent
		placed.append(Rect2(frame.position, extent))
	queue_redraw()


func _pin_frame(pin: Control) -> Control:
	return pin.get_parent() as Control if _playback else pin


static func keep_focus_visible(frame: ScrollContainer) -> void:
	if not is_instance_valid(frame) or not frame.is_visible_in_tree() or not frame.clip_contents:
		return
	var focused := frame.get_viewport().gui_get_focus_owner()
	if focused != null and frame.is_ancestor_of(focused):
		frame.ensure_control_visible(focused)


func _pin_position(anchor: Vector2, extent: Vector2, placed: Array[Rect2]) -> Vector2:
	var gap := float(UITheme.px(14))
	var limit := (size - extent).max(Vector2.ZERO)
	var sides := [gap, -gap - extent.x]
	if anchor.x + gap + extent.x > size.x:
		sides.reverse()
	var best := Vector2.ZERO
	var least_overlap := INF
	for row in [0, -1, 1, -2, 2, -3, 3]:
		for offset: float in sides:
			var origin := Vector2(anchor.x + offset, anchor.y - extent.y * 0.5 + row * (extent.y + gap))
			origin = origin.clamp(Vector2.ZERO, limit)
			var box := Rect2(origin, extent).grow(UITheme.px(3))
			var overlap := gap * gap if box.has_point(anchor) else 0.0
			for other in placed:
				overlap += box.intersection(other).get_area()
			if overlap < least_overlap:
				least_overlap = overlap
				best = origin
			if is_zero_approx(overlap):
				return origin
	return best


static func make_marker(caption: String, people: Array, action: Callable = Callable()) -> UIButton:
	return make_playback_marker(caption, "place" if people.is_empty() else "visit", action, false, people)


static func make_playback_marker(caption: String, variant: String, action: Callable,
		pending: bool = false, people: Array = [], glyph: String = "", visits: int = 0) -> UIButton:
	var pin := UIButton.new(caption, variant)
	pin.selector_prefix = "map"
	pin.font_key = "font_size_hud"
	pin.tooltip_text = caption
	pin.accessibility_name = caption
	if action.is_valid():
		pin.pressed.connect(action)
	else:
		pin.disabled = true
		pin.focus_mode = Control.FOCUS_NONE
		pin.mouse_filter = Control.MOUSE_FILTER_IGNORE
		pin.mouse_default_cursor_shape = Control.CURSOR_ARROW
	if variant == "exit" or (variant == "nav" and not pending):
		pin.custom_minimum_size = Vector2(UITheme.px(96), UITheme.px(36))
		return pin

	pin.text = ""
	var selector := "map." + variant
	var ink := UITheme.text_color(selector)
	var row := HBoxContainer.new()
	row.mouse_filter = Control.MOUSE_FILTER_IGNORE
	row.alignment = BoxContainer.ALIGNMENT_CENTER
	row.add_theme_constant_override("separation", UITheme.px(7))
	pin.add_child(row)
	row.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	row.offset_left = UITheme.px(9)
	row.offset_right = -UITheme.px(9)

	var is_visit := variant in ["visit", "done"]
	var cast := people.slice(0, 2)
	var names := PackedStringArray()
	for person: Dictionary in cast:
		names.append(str(person.get("name", "")))
	if is_visit:
		var portraits := HBoxContainer.new()
		portraits.mouse_filter = Control.MOUSE_FILTER_IGNORE
		portraits.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		portraits.add_theme_constant_override("separation", -UITheme.px(8))
		row.add_child(portraits)
		if cast.is_empty():
			portraits.add_child(_medallion(null, 38, "message-circle"))
		else:
			for person: Dictionary in cast:
				portraits.add_child(_medallion(person.get("texture"), 44 if cast.size() == 1 else 34))
		portraits.custom_minimum_size.x = UITheme.px([38, 44, 60][cast.size()])
	else:
		if glyph.is_empty():
			glyph = "chevron-left" if variant == "nav" else "map-pin"
		row.add_child(_map_icon(glyph, 16, ink))

	var labels := VBoxContainer.new()
	labels.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	labels.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	labels.mouse_filter = Control.MOUSE_FILTER_IGNORE
	labels.add_theme_constant_override("separation", 0)
	row.add_child(labels)
	var text_width := 0.0
	if not names.is_empty() or variant == "done":
		var identity := HBoxContainer.new()
		identity.mouse_filter = Control.MOUSE_FILTER_IGNORE
		identity.add_theme_constant_override("separation", UITheme.px(6))
		labels.add_child(identity)
		if not names.is_empty():
			var name_label := _map_label("、".join(names), ink, selector, true)
			text_width = _label_width(name_label)
			name_label.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
			name_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			identity.add_child(name_label)
			pin.tooltip_text = "、".join(names) + " · " + caption
		if variant == "done":
			var status := _map_label("已交谈", Color(ink, ink.a * 0.75), selector, false)
			status.add_theme_font_size_override("font_size", maxi(10, status.get_theme_font_size("font_size") - UITheme.px(3)))
			identity.add_child(status)
			text_width += _label_width(status) + UITheme.px(6)
			pin.tooltip_text += " · 已交谈"
		pin.accessibility_name = pin.tooltip_text
	var text_ink := Color(ink, ink.a * 0.82) if not names.is_empty() else ink
	var title := _map_label(caption, text_ink, selector, not is_visit)
	text_width = maxf(text_width, _label_width(title))
	title.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	labels.add_child(title)
	if pending and not is_visit:
		var notice := UIButton.new(str(visits) if visits > 0 else "!", "notice")
		notice.name = "MapNotice"
		notice.selector_prefix = "map"
		notice.disabled = true
		notice.focus_mode = Control.FOCUS_NONE
		notice.mouse_filter = Control.MOUSE_FILTER_IGNORE
		notice.font_key = "font_size_hud"
		notice.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		notice.custom_minimum_size = Vector2.ONE * UITheme.px(20)
		row.add_child(notice)
	elif is_visit:
		row.add_child(_map_icon("check" if variant == "done" else "chevron-right", 14, ink))

	var fixed_width := float(UITheme.px(18) + UITheme.px(7) * (row.get_child_count() - 1))
	for child: Control in row.get_children():
		if child != labels:
			fixed_width += child.get_combined_minimum_size().x
	var max_text := UITheme.px(142 if is_visit else 115)
	pin.custom_minimum_size = Vector2(fixed_width + minf(text_width, max_text),
		maxf(UITheme.px(58 if is_visit else 32), row.get_combined_minimum_size().y + UITheme.px(8)))
	pin.set_meta("map_preferred_width", pin.custom_minimum_size.x)
	return pin


static func _label_width(label: Label) -> float:
	return label.get_theme_font("font").get_string_size(label.text, HORIZONTAL_ALIGNMENT_LEFT, -1,
		label.get_theme_font_size("font_size")).x


static func _map_label(caption: String, ink: Color, selector: String, prominent: bool) -> Label:
	var label := Label.new()
	label.text = caption
	label.add_theme_font_override("font", UITheme.font("name" if prominent else "body", prominent))
	var props := UITheme.style_props(selector)
	var base := UITheme.fsize("font_size_hud")
	var font_size := UITheme.px(float(props["font_size"])) if props.has("font_size") else base
	if prominent:
		font_size += UITheme.px(2)
	label.add_theme_font_size_override("font_size", font_size)
	label.add_theme_color_override("font_color", ink)
	label.mouse_filter = Control.MOUSE_FILTER_IGNORE
	return label


static func _map_icon(glyph: String, side: int, tint: Color) -> TextureRect:
	var image := TextureRect.new()
	image.texture = UITheme.icon(glyph, tint, UITheme.px(side))
	image.custom_minimum_size = Vector2.ONE * UITheme.px(side)
	image.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	image.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	image.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	image.mouse_filter = Control.MOUSE_FILTER_IGNORE
	return image


static func _medallion(texture: Texture2D, side: int, fallback: String = "user-round") -> Panel:
	var frame := Panel.new()
	frame.custom_minimum_size = Vector2.ONE * UITheme.px(side)
	frame.add_theme_stylebox_override("panel", UITheme.style("map.portrait"))
	frame.clip_children = CanvasItem.CLIP_CHILDREN_AND_DRAW
	frame.mouse_filter = Control.MOUSE_FILTER_IGNORE
	var face := _avatar(texture)
	var image := TextureRect.new() if face != null else _map_icon(fallback, 20, UITheme.text_color("map.portrait"))
	if face != null:
		image.texture = face
		image.texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
		image.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		image.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_COVERED
		image.mouse_filter = Control.MOUSE_FILTER_IGNORE
	frame.add_child(image)
	image.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	var inset := UITheme.px(2 if face != null else side * 0.22)
	image.offset_left = inset
	image.offset_top = inset
	image.offset_right = -inset
	image.offset_bottom = -inset
	return frame


static func _avatar(texture: Texture2D) -> Texture2D:
	if texture == null:
		return null
	if texture.has_meta("map_head_thumbnail"):
		return texture.get_meta("map_head_thumbnail")
	var original := texture.get_image()
	if original == null or original.is_empty():
		return null
	if original.is_compressed() and original.decompress() != OK:
		return null
	original.clear_mipmaps()
	var dimensions := Vector2(original.get_size())
	var image := original.duplicate() as Image
	var factor := minf(1.0, 192.0 / maxf(dimensions.x, dimensions.y))
	image.resize(maxi(1, roundi(dimensions.x * factor)), maxi(1, roundi(dimensions.y * factor)), Image.INTERPOLATE_BILINEAR)
	var bounds := image.get_used_rect()
	if not bounds.has_area():
		return null
	# A faint matting halo can span the entire canvas. Frame the visible figure.
	image.convert(Image.FORMAT_RGBA8)
	var pixels := image.get_data()
	for alpha in range(3, pixels.size(), 4):
		if pixels[alpha] < 20:
			pixels[alpha] = 0
	image.set_data(image.get_width(), image.get_height(), false, Image.FORMAT_RGBA8, pixels)
	var solid := image.get_used_rect()
	if solid.has_area():
		bounds = solid
	var top := Rect2i(bounds.position, Vector2i(bounds.size.x, maxi(1, roundi(bounds.size.y * 0.125))))
	var hair := image.get_region(top).get_used_rect()
	var head_x: float = top.position.x + hair.position.x + hair.size.x * 0.5 if hair.has_area() else bounds.get_center().x
	var extent := Vector2(bounds.size)
	var crown := hair.size.x * 1.25 if hair.size.x < extent.x * 0.9 else 0.0
	var height := maxf(extent.y * 0.24, crown) if extent.y > extent.x * 1.35 else extent.y * 0.94
	var side := maxf(1.0, minf(extent.x, height))
	var start := Vector2(head_x - side * 0.5, bounds.position.y - side * 0.04)
	var authored: Variant = texture.get_meta("stage_anchors", {}).get("head")
	var sample := Vector2(image.get_size())
	if authored is Array and authored.size() == 2 and typeof(authored[0]) in [TYPE_FLOAT, TYPE_INT] and typeof(authored[1]) in [TYPE_FLOAT, TYPE_INT]:
		var uv := Vector2(authored[0], authored[1])
		if uv.is_finite() and uv == uv.clamp(Vector2.ZERO, Vector2.ONE):
			start = uv * sample - Vector2(side * 0.5, side * 0.20)
	start = start.clamp(Vector2.ZERO, sample - Vector2.ONE * side)
	var region := Rect2(start * dimensions / sample, Vector2.ONE * side * dimensions / sample)
	var cropped := original.get_region(Rect2i(region))
	cropped.resize(128, 128, Image.INTERPOLATE_LANCZOS)
	cropped.generate_mipmaps()
	var portrait := ImageTexture.create_from_image(cropped)
	texture.set_meta("map_head_thumbnail", portrait)
	return portrait
