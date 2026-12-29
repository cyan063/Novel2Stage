extends Control
## 纯表情气泡；舞台负责将圆点尾巴朝向立绘头部。

const ICON_SIZE := 52
const CLOUD_SIZE := Vector2(79, 57)
const PACK_PATH := "res://ui/icons/cloud_moods.json"
static var _catalog: Dictionary = {}
static var _textures: Dictionary = {}
static var _cloud: Dictionary = {}
static var _cloud_texture: Texture2D

var _surface: StyleBox
var _icon: TextureRect
var _pop: Tween
var _tail_from: Vector2 = Vector2.ZERO
var _tail_to: Vector2 = Vector2.ZERO
var _shown_mood: String = ""
var _icon_origin: Vector2
var _motion_elapsed: float = 0.0
var _motion_allowed: bool = true
var _use_cloud: bool = false


static func builtin_pack() -> Dictionary:
	var data: Variant = JSON.parse_string(FileAccess.get_file_as_string(PACK_PATH))
	return data if data is Dictionary else {}


static func catalog() -> Dictionary:
	if _catalog.is_empty():
		var data: Variant = JSON.parse_string(FileAccess.get_file_as_string("res://ui/icons/stage_moods.json"))
		_catalog = data if data is Dictionary else {}
		_cloud = builtin_pack().get("head_bubble", {})
		if not _cloud.is_empty():
			_catalog["expressions"].merge(_cloud.get("expressions", {}), true)
			_catalog["icons"].merge(_cloud.get("icons", {}), true)
			var svg: String = (
				"<svg xmlns='http://www.w3.org/2000/svg' width='79' height='57' viewBox='0 0 100 100' preserveAspectRatio='none'>" +
				"<defs><linearGradient id='paper' x2='0' y2='1'><stop stop-color='%s'/><stop offset='.7' stop-color='%s'/><stop offset='1' stop-color='%s'/></linearGradient></defs>" +
				"<path fill='url(#paper)' stroke='%s' stroke-width='1.4' d='%s'/></svg>"
			) % [_cloud["fill_top"], _cloud["fill"], _cloud["fill_bottom"], _cloud["border"], _cloud["path"]]
			_cloud_texture = _texture_from_svg(svg)
	return _catalog


func _init() -> void:
	catalog()
	name = "HeadBubble"
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	visible = false
	add_to_group(UITheme.GROUP)

	_icon = TextureRect.new()
	_icon.name = "MoodIcon"
	_icon.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_icon.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	_icon.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	add_child(_icon)


func _ready() -> void:
	refresh_theme()


func refresh_theme() -> void:
	_surface = UITheme.style("mood")
	_use_cloud = _cloud_texture != null and not _surface is StyleBoxTexture and not UITheme.has_component_override("mood")
	var side: float = float(UITheme.px(ICON_SIZE if not _use_cloud else 46))
	_icon.size = Vector2(side, side)
	_icon.pivot_offset = _icon.size * 0.5
	if _use_cloud:
		size = CLOUD_SIZE * (float(UITheme.px(ICON_SIZE)) / ICON_SIZE)
		_icon_origin = (size - _icon.size) * 0.5
	else:
		size = _icon.size + _surface.get_minimum_size()
		_icon_origin = Vector2(_surface.get_margin(SIDE_LEFT), _surface.get_margin(SIDE_TOP))
	_reset_motion()
	update_icon()
	queue_redraw()


func present(expression: String, animate: bool, new_speaker: bool) -> void:
	var mood: String = str(_catalog.get("expressions", {}).get(expression, ""))
	if mood == "":
		dismiss()
		return
	var changed: bool = new_speaker or not visible or mood != _shown_mood
	_shown_mood = mood
	if changed:
		_reset_motion()
		update_icon()
	visible = true
	if changed or not animate:
		_stop_pop()
		if animate:
			scale = Vector2(0.89, 0.89)
			modulate.a = 0.58
			_pop = create_tween().set_parallel(true)
			_pop.tween_property(self, "modulate:a", 1.0, 0.12)
			_pop.tween_property(self, "scale", Vector2.ONE, 0.17).set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)


func set_motion_allowed(allowed: bool) -> void:
	if _motion_allowed == allowed:
		return
	_motion_allowed = allowed
	if not allowed:
		_stop_pop()
		_reset_motion()


func advance_motion(delta: float) -> void:
	if not _motion_allowed or not visible:
		return
	var motion: Dictionary = _cloud.get("motions", {}).get(_shown_mood, {})
	if motion.is_empty():
		return
	var duration: float = float(motion["duration"])
	_motion_elapsed = fposmod(_motion_elapsed + delta, duration)
	var phase: float = _motion_elapsed / duration
	var frames: Array = motion["keyframes"]
	for i in range(1, frames.size()):
		var next: Dictionary = frames[i]
		if phase > float(next["at"]):
			continue
		var prev: Dictionary = frames[i - 1]
		var weight: float = smoothstep(float(prev["at"]), float(next["at"]), phase)
		var offset := Vector2(
			lerpf(float(prev.get("x", 0)), float(next.get("x", 0)), weight),
			lerpf(float(prev.get("y", 0)), float(next.get("y", 0)), weight)
		)
		_icon.position = _icon_origin + offset * (_icon.size.x / 46.0)
		_icon.rotation_degrees = lerpf(float(prev.get("rotation", 0)), float(next.get("rotation", 0)), weight)
		_icon.scale = Vector2.ONE * lerpf(float(prev.get("scale", 1)), float(next.get("scale", 1)), weight)
		return


func _reset_motion() -> void:
	_motion_elapsed = 0.0
	_icon.position = _icon_origin
	_icon.rotation = 0.0
	_icon.scale = Vector2.ONE


func update_icon() -> void:
	if _shown_mood == "":
		return
	_icon.texture = UITheme.asset_texture("mood_icon_" + _shown_mood)
	if _icon.texture == null:
		_icon.texture = _load_icon(_shown_mood)


func move_near(brows: PackedVector2Array, faces_left: bool, bounds: Rect2, faces: Array[Rect2]) -> void:
	var preferred: int = 0 if faces_left else 1
	var gap: float = clampf(size.x * 0.18, 9.0, 18.0)
	var limit: Vector2 = (bounds.end - size).max(bounds.position)
	var best_cost: float = INF
	var best_position: Vector2 = bounds.position
	var best_brow: Vector2 = brows[preferred]
	for raised: bool in [false, true]:
		for side: int in [preferred, 1 - preferred]:
			var brow: Vector2 = brows[side]
			var ideal_x: float = brow.x - gap - size.x if side == 0 else brow.x + gap
			var ideal_y: float = clampf(brow.y - size.y * 0.58, bounds.position.y, limit.y)
			var x: float = clampf(ideal_x, bounds.position.x, limit.x)
			var y: float = ideal_y
			if raised:
				for face in faces:
					if face.position.x < x + size.x and face.end.x > x and face.position.y < ideal_y + size.y and face.end.y > ideal_y - size.y * 0.4:
						y = minf(y, face.position.y - size.y - 4.0)
			var placed := Vector2(x, maxf(y, bounds.position.y))
			var footprint := Rect2(placed, size)
			var cost: float = absf(x - ideal_x) * size.y + (ideal_y - placed.y) * size.x * 0.04
			for face in faces:
				cost += footprint.intersection(face).get_area() * 2.0
			if cost < best_cost:
				best_cost = cost
				best_position = placed
				best_brow = brow
	position = best_position
	var center: Vector2 = size * 0.5
	var toward: Vector2 = (best_brow - position - center).normalized()
	if toward.is_zero_approx():
		toward = Vector2.RIGHT if faces_left else Vector2.LEFT
	var rim: Vector2 = center + toward / (toward / center).length()
	var first: Vector2 = rim + toward * 1.0
	var last: Vector2 = rim + toward * 10.0
	pivot_offset = last
	if not first.is_equal_approx(_tail_from) or not last.is_equal_approx(_tail_to):
		_tail_from = first
		_tail_to = last
		queue_redraw()


func dismiss() -> void:
	_shown_mood = ""
	hide()
	_stop_pop()
	_reset_motion()


func _stop_pop() -> void:
	if _pop != null and _pop.is_valid():
		_pop.kill()
	scale = Vector2.ONE
	modulate.a = 1.0


func _draw() -> void:
	if _surface == null:
		return
	if _use_cloud:
		draw_texture_rect(_cloud_texture, Rect2(Vector2.ZERO, size), false)
		_draw_dot(_tail_from, 3.8, Color(_cloud["fill"]), Color(_cloud["border"]), 0.8)
		_draw_dot(_tail_to, 2.0, Color(_cloud["fill"]), Color(_cloud["border"]), 0.8)
		return
	draw_style_box(_surface, Rect2(Vector2.ZERO, size))
	if _surface is StyleBoxFlat:
		var style: StyleBoxFlat = _surface
		var rim: float = minf(1.1, float(style.border_width_bottom))
		_draw_dot(_tail_from, 5.6, style.bg_color, style.border_color, rim)
		_draw_dot(_tail_to, 2.7, style.bg_color, style.border_color, rim)


func _draw_dot(at: Vector2, radius: float, fill: Color, edge: Color, rim: float) -> void:
	if _tail_from == _tail_to:
		return
	if rim > 0.0:
		draw_circle(at, radius + rim, edge, true, -1.0, true)
	draw_circle(at, radius, fill, true, -1.0, true)


static func _load_icon(mood: String) -> Texture2D:
	if _textures.has(mood):
		return _textures[mood]
	var spec: Dictionary = _catalog.get("icons", {}).get(mood, {})
	if spec.is_empty():
		return null
	var ink: String = str(spec["ink"])
	var art: String = str(spec["art"]).replace("currentColor", ink)
	var svg: String = "<svg xmlns='http://www.w3.org/2000/svg' width='48' height='48' viewBox='0 0 48 48' fill='none' stroke='%s' stroke-linecap='round' stroke-linejoin='round'>%s</svg>" % [ink, art]
	var texture: Texture2D = _texture_from_svg(svg)
	_textures[mood] = texture
	return texture


static func _texture_from_svg(svg: String) -> Texture2D:
	var img := Image.new()
	if img.load_svg_from_string(svg, 2.0) != OK:
		return null
	return ImageTexture.create_from_image(img)
