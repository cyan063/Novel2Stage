extends VBoxContainer
## Loading panel for the library and workshop pages.

enum Layout { CHARACTERS, PORTRAITS, MEDIA_LIST, STAGE, BOOKS, OVERVIEW, CHAPTERS }

var _message: Label
var _progress: UIProgress
var _skeleton: Skeleton


func _init(icon: String, layout: Layout = Layout.CHARACTERS) -> void:
	size_flags_vertical = Control.SIZE_EXPAND_FILL
	add_theme_constant_override("separation", UITheme.space(3))
	hide()

	var status_card := UIPanel.new("card", {"pad_h": float(UITheme.space(4)), "pad_v": float(UITheme.space(3))})
	add_child(status_card)
	var header := HBoxContainer.new()
	header.add_theme_constant_override("separation", UITheme.space(3))
	status_card.add_child(header)
	var symbol := UIIcon.new(icon, "accent")
	symbol.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	header.add_child(symbol)
	_message = UITheme.label("", "text_primary", "font_size_base")
	_message.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_message.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	header.add_child(_message)
	_progress = inline_progress()
	header.add_child(_progress)
	_skeleton = Skeleton.new()
	_skeleton.layout = layout
	add_child(_skeleton)


static func inline_progress() -> UIProgress:
	var progress := UIProgress.new()
	progress.custom_minimum_size = Vector2(UITheme.px(92), UITheme.px(4))
	progress.size_flags_horizontal = Control.SIZE_SHRINK_END
	progress.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	progress.visibility_changed.connect(func() -> void: progress.indeterminate = progress.is_visible_in_tree())
	progress.hide()
	return progress


func set_message(message: String, loading: bool = false) -> void:
	_message.text = message
	_progress.visible = loading
	_skeleton.visible = loading
	visible = not message.is_empty()


func set_layout(layout: Layout) -> void:
	_skeleton.layout = layout
	_skeleton.queue_redraw()


class Skeleton extends Control:
	var layout: Layout
	var _phase: float = 0.0
	var _surface: StyleBox
	var _placeholder := StyleBoxFlat.new()

	func _init() -> void:
		size_flags_vertical = Control.SIZE_EXPAND_FILL
		mouse_filter = Control.MOUSE_FILTER_IGNORE
		add_to_group(UITheme.GROUP)
		resized.connect(queue_redraw)
		visibility_changed.connect(refresh_theme)
		refresh_theme()

	func refresh_theme() -> void:
		_surface = UITheme.style("panel.card")
		_placeholder.set_corner_radius_all(UITheme.px(5))
		set_process(is_visible_in_tree() and not UITheme.reduce_motion)
		queue_redraw()

	func _process(delta: float) -> void:
		_phase = fposmod(_phase + delta / 1.6, 1.0)
		queue_redraw()

	func _draw() -> void:
		var gap: float = UITheme.space(3)
		var padding: float = UITheme.space(4)
		_placeholder.bg_color = UITheme.col("text_muted", 0.13 + 0.04 * cos(_phase * TAU))
		if layout == Layout.OVERVIEW:
			_draw_overview(gap, padding)
			return
		if layout == Layout.CHAPTERS:
			_draw_chapters(padding)
			return
		if layout == Layout.BOOKS:
			_draw_books(gap, padding)
			return
		if layout == Layout.STAGE:
			_draw_stage(gap, padding)
			return
		if layout == Layout.MEDIA_LIST:
			draw_style_box(_surface, Rect2(Vector2.ZERO, size))
			_draw_list(padding, size.x - 2.0 * padding)
			return

		var sidebar: int = 210 if layout == Layout.PORTRAITS else 330
		var list_width: float = minf(UITheme.px(sidebar), size.x * 0.36)
		var detail_x: float = list_width + gap
		var detail_width: float = size.x - detail_x
		if detail_width <= 0.0:
			return
		draw_style_box(_surface, Rect2(0, 0, list_width, size.y))
		draw_style_box(_surface, Rect2(detail_x, 0, detail_width, size.y))
		_draw_list(padding, list_width - 2.0 * padding)

		var detail := Rect2(detail_x + padding, padding, detail_width - 2.0 * padding, size.y - 2.0 * padding)
		if layout == Layout.PORTRAITS:
			_draw_portraits(detail, gap)
		else:
			_draw_character(detail, gap)

	func _draw_list(padding: float, width: float) -> void:
		var row_height: float = UITheme.px(62)
		var avatar: float = UITheme.px(36)
		var line: float = UITheme.px(10)
		var gap: float = UITheme.space(3)
		var rows: int = clampi(floori((size.y - 2.0 * padding) / row_height), 0, 5)
		var text_x: float = padding + avatar + gap
		var text_width: float = width - avatar - gap
		if layout == Layout.MEDIA_LIST:
			text_width = minf(text_width, UITheme.px(420))
		for i in range(rows):
			var y: float = padding + i * row_height
			_block(Rect2(padding, y, minf(avatar, width), avatar))
			_block(Rect2(text_x, y + line * 0.4, text_width * 0.65, line))
			_block(Rect2(text_x, y + 2.0 * line, text_width * 0.4, line))

	func _draw_character(detail: Rect2, gap: float) -> void:
		var line: float = UITheme.px(10)
		var portrait_width: float = minf(UITheme.px(118), detail.size.x * 0.25)
		var portrait_height: float = UITheme.px(174)
		var text_x: float = detail.position.x + portrait_width + gap
		var text_width: float = detail.end.x - text_x
		_block(Rect2(detail.position, Vector2(portrait_width, portrait_height)))
		_block(Rect2(text_x, detail.position.y, text_width * 0.38, 1.6 * line))
		_block(Rect2(text_x, detail.position.y + 3.0 * line, text_width * 0.67, line))
		_block(Rect2(text_x, detail.position.y + 5.0 * line, text_width * 0.49, line))
		for i in range(3):
			var y: float = detail.position.y * 2.0 + portrait_height + i * UITheme.px(54)
			_block(Rect2(detail.position.x, y, detail.size.x, UITheme.px(30)))

	func _draw_portraits(detail: Rect2, gap: float) -> void:
		var title: float = UITheme.px(18)
		var top: float = detail.position.y + title + gap
		var portrait_width: float = minf(UITheme.px(266), detail.size.x * 0.4)
		var height: float = minf(UITheme.px(365), detail.end.y - top)
		_block(Rect2(detail.position.x, detail.position.y, minf(detail.size.x, UITheme.px(130)), title))
		_block(Rect2(detail.position.x, top, portrait_width, height))
		var grid_x: float = detail.position.x + portrait_width + gap
		var grid_width: float = detail.end.x - grid_x
		_block(Rect2(grid_x, top, grid_width, UITheme.px(30)))
		var tile: float = minf(UITheme.px(108), (grid_width - 3.0 * gap) / 4.0)
		for i in range(4):
			_block(Rect2(grid_x + i * (tile + gap), top + UITheme.px(30) + gap, tile, tile))

	func _draw_stage(gap: float, padding: float) -> void:
		var scenes_width: float = minf(UITheme.px(270), size.x * 0.24)
		var slots_width: float = minf(UITheme.px(400), size.x * 0.35)
		var script_x: float = scenes_width + gap
		var slots_x: float = size.x - slots_width
		var script_width: float = slots_x - script_x - gap
		if script_width <= 0.0:
			return
		draw_style_box(_surface, Rect2(0, 0, scenes_width, size.y))
		draw_style_box(_surface, Rect2(script_x, 0, script_width, size.y))
		draw_style_box(_surface, Rect2(slots_x, 0, slots_width, size.y))
		_draw_list(padding, scenes_width - 2.0 * padding)

		var line: float = UITheme.px(10)
		var script_inner: float = script_width - 2.0 * padding
		_block(Rect2(script_x + padding, padding, script_inner * 0.24, line * 1.6))
		for i in range(5):
			var y: float = padding + UITheme.px(42) + i * UITheme.px(62)
			_block(Rect2(script_x + padding, y, script_inner * 0.2, line))
			_block(Rect2(script_x + padding, y + 2.0 * line, script_inner * 0.76, line))

		var slots_inner: float = slots_width - 2.0 * padding
		var slot_gap: float = UITheme.space(1)
		var slot_width: float = (slots_inner - 6.0 * slot_gap) / 7.0
		_block(Rect2(slots_x + padding, padding, slots_inner * 0.48, line * 1.6))
		for i in range(7):
			var x: float = slots_x + padding + i * (slot_width + slot_gap)
			_block(Rect2(x, padding + UITheme.px(38), slot_width, UITheme.px(100)))
		for i in range(2):
			var y: float = padding + UITheme.px(168) + i * UITheme.px(46)
			_block(Rect2(slots_x + padding, y, slots_inner, UITheme.px(26)))

	func _draw_books(gap: float, padding: float) -> void:
		var width: float = minf(size.x, UITheme.px(348))
		if width <= 0.0:
			return
		var height: float = UITheme.px(114)
		var columns: int = maxi(1, floori((size.x + gap) / (width + gap)))
		var cover: float = minf(UITheme.px(64), width * 0.26)
		var line: float = UITheme.px(10)
		for i in range(6):
			var x: float = (i % columns) * (width + gap)
			var y: float = floorf(float(i) / columns) * (height + gap)
			if y + height > size.y:
				break
			draw_style_box(_surface, Rect2(x, y, width, height))
			_block(Rect2(x + padding, y + padding, cover, height - 2.0 * padding))
			var text_x: float = x + padding + cover + gap
			var text_width: float = x + width - padding - text_x
			_block(Rect2(text_x, y + UITheme.px(27), text_width * 0.7, 1.3 * line))
			_block(Rect2(text_x, y + UITheme.px(54), text_width * 0.36, line))
			_block(Rect2(text_x, y + UITheme.px(79), text_width, UITheme.px(4)))

	func _draw_overview(gap: float, padding: float) -> void:
		var width: float = size.x - UITheme.space(3)
		var inner: float = width - 2.0 * padding
		if inner <= 0.0:
			return
		var line: float = UITheme.px(10)
		var next_height: float = UITheme.px(76)
		draw_style_box(_surface, Rect2(0, 0, width, minf(next_height, size.y)))
		_block(Rect2(padding, padding, minf(inner * 0.25, UITheme.px(180)), 1.5 * line))
		_block(Rect2(padding, padding + 2.6 * line, minf(inner * 0.5, UITheme.px(360)), line))
		var button_width: float = minf(inner * 0.22, UITheme.px(112))
		_block(Rect2(width - padding - button_width, padding, button_width, UITheme.px(36)))

		var y: float = next_height + gap
		var brief_height: float = UITheme.px(138)
		if y >= size.y:
			return
		draw_style_box(_surface, Rect2(0, y, width, minf(brief_height, size.y - y)))
		_block(Rect2(padding, y + padding, minf(inner * 0.2, UITheme.px(128)), 1.4 * line))
		_block(Rect2(padding, y + padding + 2.8 * line, inner, UITheme.px(76)))

		y += brief_height + gap
		if y >= size.y:
			return
		var columns: int = 4 if size.x >= UITheme.px(820) else 2
		var tile_height: float = UITheme.px(52)
		var tile_gap: float = UITheme.space(2)
		var tile_width: float = (inner - (columns - 1) * tile_gap) / columns
		var tiles_y: float = y + padding + UITheme.px(28)
		var end_y: float = tiles_y + (8.0 / columns) * (tile_height + tile_gap) - tile_gap + padding
		draw_style_box(_surface, Rect2(0, y, width, minf(end_y, size.y) - y))
		_block(Rect2(padding, y + padding, minf(inner * 0.2, UITheme.px(128)), 1.4 * line))
		for i in range(8):
			var tile_x: float = padding + (i % columns) * (tile_width + tile_gap)
			var tile_y: float = tiles_y + floorf(float(i) / columns) * (tile_height + tile_gap)
			_block(Rect2(tile_x, tile_y, tile_width, tile_height))

		y = end_y + gap
		if y >= size.y:
			return
		var detail_columns: int = 2 if size.x >= UITheme.px(860) else 1
		var detail_width: float = (width - (detail_columns - 1) * gap) / detail_columns
		for i in range(detail_columns):
			var x: float = i * (detail_width + gap)
			draw_style_box(_surface, Rect2(x, y, detail_width, minf(UITheme.px(94), size.y - y)))
			_block(Rect2(x + padding, y + padding, minf(detail_width * 0.26, UITheme.px(128)), 1.4 * line))
			_block(Rect2(x + padding, y + padding + 3.0 * line, detail_width * 0.55, line))

	func _draw_chapters(padding: float) -> void:
		var inner: float = size.x - 2.0 * padding
		if inner <= 0.0:
			return
		var line: float = UITheme.px(10)
		var header_height: float = UITheme.px(96)
		draw_style_box(_surface, Rect2(0, 0, size.x, minf(header_height, size.y)))
		_block(Rect2(padding, padding, minf(inner * 0.35, UITheme.px(230)), 1.5 * line))
		_block(Rect2(padding, padding + UITheme.px(41), minf(inner * 0.42, UITheme.px(340)), line))
		var button_width: float = minf(inner * 0.19, UITheme.px(148))
		for i in range(2):
			var x: float = size.x - padding - button_width - i * (button_width + UITheme.space(3))
			_block(Rect2(x, padding + UITheme.px(32), button_width, UITheme.px(32)))

		var gap: float = UITheme.space(1)
		var first_y: float = header_height + UITheme.space(3)
		var row_height: float = UITheme.px(38) + 2.0 * UITheme.space(1.5)
		var rows: int = clampi(floori((size.y - first_y + gap) / (row_height + gap)), 0, 10)
		var title_x: float = padding + UITheme.px(56)
		var right_column: float = minf(inner * 0.13, UITheme.px(110))
		for i in range(rows):
			var y: float = first_y + i * (row_height + gap)
			var middle: float = y + row_height * 0.5
			draw_style_box(_surface, Rect2(0, y, size.x, row_height))
			_block(Rect2(padding, middle - line, UITheme.px(35), 2.0 * line))
			var title_width: float = minf(inner * 0.28, UITheme.px(230 - (i % 3) * 36))
			_block(Rect2(title_x, middle - 0.65 * line, title_width, 1.3 * line))
			for j in range(3):
				var x: float = size.x - padding - (j + 1) * right_column
				_block(Rect2(x, middle - 0.5 * line, right_column * 0.66, line))

	func _block(rect: Rect2) -> void:
		if rect.has_area() and rect.end.y <= size.y - UITheme.space(3):
			draw_style_box(_placeholder, rect)
