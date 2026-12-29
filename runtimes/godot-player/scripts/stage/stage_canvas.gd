class_name StageCanvas
extends Control
## 2.5D 视觉小说舞台画布（虚拟摄像机推拉/震屏、Ken Burns 呼吸、表情叠化、说话微跳与电影暗角）。

const Direction = preload("res://scripts/stage/scene_direction.gd")
const Presentation = preload("res://scripts/stage/presentation_constants.gd")
const VNStyleScript = preload("res://scripts/stage/vn_style.gd")
const HeadBubbleScript = preload("res://scripts/stage/head_bubble.gd")
const Lighting = preload("res://scripts/stage/scene_lighting.gd")
const TransitionsShader = preload("res://shaders/transitions.gdshader")
const StageFX = preload("res://scripts/stage/stage_fx.gd")

const SLOT_W_RATIO: float = 0.3800
const SLOT_H_RATIO: float = 0.9100
const SLOT_BOTTOM_RATIO: float = -0.0120
const STEP_OFFSET_RATIO: float = 0.04
const CAMERA_REST_ZOOM: float = 1.015
const SPEAKER_FOCUS_SCALE: float = 1.012
const STAGE_FLOOR_RATIO: float = 0.69

var loader: Node = null
var plugin_host: Node = null
var pkg: Dictionary = {}
var _mask_tex_cache: Dictionary = {}
var camera_rig: Control
var bg_back: TextureRect
var bg_front: TextureRect
var char_layer: Control
var _ground_fx_layer: Node2D
var _flipbook_layer: Node2D
var _flipbook_specs: Dictionary = {}
var _portrait_fx_anchors: Dictionary = {}
var _fx_glow_material: CanvasItemMaterial
var _wide_framing: bool = false
var weather_particles: CPUParticles2D
var vignette_rect: TextureRect
var bottom_scrim: TextureRect
var think_mask: ColorRect
var flash_overlay: ColorRect
var _weather_id := ""
var _weather_remaining := 0.
var _weather_strength := 0.
var _flash: Tween
var _shake: Tween
var head_bubble: Control
var _bubble_cid: String = ""
var item_popup_card: PanelContainer
var item_popup_tex: TextureRect
var item_popup_tag_lbl: Label
var item_popup_title_lbl: Label
var item_popup_desc_lbl: Label
var event_cg_active: bool = false
var _active_item: Dictionary = {}
var _cg_layer_tween: Tween = null
var _item_popup_tween: Tween = null

var slots_by_char: Dictionary = {}
var stage_state: Dictionary = {}
var _move_tweens: Dictionary = {}
var current_bg_id: String = ""
var background_transitions_enabled: bool = true
var _background_tween: Tween
var _outgoing_shot: Control
var current_tint: Color = Color.WHITE
var _atmosphere: Dictionary = {}
var _lighting_tween: Tween
var _front_art: String = ""
var _back_art: String = ""
var _front_exact: bool
var _back_exact: bool

var _last_focused_cid: String = ""
var _speaker_motion_enabled: bool = false
var _camera_focus_cid: String = ""
var _cam_cur_zoom: float = CAMERA_REST_ZOOM
var _cam_target_x: float = 0.0
var _cam_cur_x: float = 0.0
var _camera_push_zoom: float = CAMERA_REST_ZOOM
var _camera_push_remaining: float = 0.0
var _shake_offset: Vector2 = Vector2.ZERO
var constrain_slots_to_16_9: bool = true


func _init() -> void:
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	clip_contents = true
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	_build_layers()


func _build_layers() -> void:
	var backdrop: ColorRect = ColorRect.new()
	backdrop.color = Color("#18202C")
	backdrop.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	backdrop.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(backdrop)

	camera_rig = Control.new()
	camera_rig.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	camera_rig.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(camera_rig)

	bg_back = _make_bg_rect()
	camera_rig.add_child(bg_back)
	bg_front = _make_bg_rect()
	camera_rig.add_child(bg_front)

	_ground_fx_layer = Node2D.new()
	_ground_fx_layer.name = "GroundEffects"
	camera_rig.add_child(_ground_fx_layer)

	char_layer = Control.new()
	char_layer.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	char_layer.mouse_filter = Control.MOUSE_FILTER_IGNORE
	camera_rig.add_child(char_layer)

	_flipbook_layer = Node2D.new()
	_flipbook_layer.name = "FlipbookLayer"
	_flipbook_layer.z_index = 3
	camera_rig.add_child(_flipbook_layer)
	_fx_glow_material = CanvasItemMaterial.new()
	_fx_glow_material.blend_mode = CanvasItemMaterial.BLEND_MODE_ADD

	weather_particles = CPUParticles2D.new()
	weather_particles.emitting = false
	weather_particles.emission_shape = CPUParticles2D.EMISSION_SHAPE_RECTANGLE
	camera_rig.add_child(weather_particles)

	vignette_rect = TextureRect.new()
	vignette_rect.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	vignette_rect.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	vignette_rect.stretch_mode = TextureRect.STRETCH_SCALE
	vignette_rect.texture = VNStyleScript.make_vignette_texture(Color(0.02, 0.03, 0.06, 0.56))
	vignette_rect.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(vignette_rect)

	bottom_scrim = TextureRect.new()
	bottom_scrim.anchor_left = 0.0; bottom_scrim.anchor_right = 1.0
	bottom_scrim.anchor_top = 0.64; bottom_scrim.anchor_bottom = 1.0
	bottom_scrim.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	bottom_scrim.stretch_mode = TextureRect.STRETCH_SCALE
	bottom_scrim.texture = VNStyleScript.make_vertical_scrim(Color(0.02, 0.03, 0.05, 0.0), Color(0.02, 0.03, 0.05, 0.68))
	bottom_scrim.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(bottom_scrim)

	think_mask = ColorRect.new()
	think_mask.color = Color(0.02, 0.03, 0.07, 0.50)
	think_mask.visible = false
	think_mask.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	think_mask.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(think_mask)

	flash_overlay = ColorRect.new()
	flash_overlay.color = Color(1, 1, 1, 0)
	flash_overlay.visible = false
	flash_overlay.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	flash_overlay.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(flash_overlay)

	head_bubble = HeadBubbleScript.new()
	head_bubble.z_index = 4
	add_child(head_bubble)

	# 关键叙事信物特写陈列卡 (item_popup)
	item_popup_card = PanelContainer.new()
	item_popup_card.z_index = 5
	item_popup_card.visible = false
	item_popup_card.custom_minimum_size = Vector2(380, 168)
	item_popup_card.mouse_filter = Control.MOUSE_FILTER_IGNORE
	item_popup_card.add_theme_stylebox_override("panel", VNStyleScript.make_stylebox(
		Color(0.05, 0.06, 0.10, 0.96), VNStyleScript.COL_GOLD, 10, 8, 2, 2, 2, 18, 14
	))
	var ip_h: HBoxContainer = HBoxContainer.new()
	ip_h.add_theme_constant_override("separation", 16)
	item_popup_card.add_child(ip_h)
	item_popup_tex = TextureRect.new()
	item_popup_tex.custom_minimum_size = Vector2(128, 128)
	item_popup_tex.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	item_popup_tex.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	ip_h.add_child(item_popup_tex)
	var ip_v: VBoxContainer = VBoxContainer.new()
	ip_v.alignment = BoxContainer.ALIGNMENT_CENTER
	ip_v.add_theme_constant_override("separation", 6)
	ip_h.add_child(ip_v)
	item_popup_tag_lbl = Label.new()
	item_popup_tag_lbl.text = "❖  关键信物特写"
	item_popup_tag_lbl.add_theme_font_size_override("font_size", 13)
	item_popup_tag_lbl.add_theme_color_override("font_color", VNStyleScript.COL_GOLD)
	ip_v.add_child(item_popup_tag_lbl)
	item_popup_title_lbl = Label.new()
	item_popup_title_lbl.custom_minimum_size = Vector2(210, 0)
	item_popup_title_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	item_popup_title_lbl.add_theme_font_size_override("font_size", 21)
	item_popup_title_lbl.add_theme_color_override("font_color", Color("#FFFBEB"))
	ip_v.add_child(item_popup_title_lbl)
	item_popup_desc_lbl = Label.new()
	item_popup_desc_lbl.custom_minimum_size = Vector2(210, 0)
	item_popup_desc_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	item_popup_desc_lbl.add_theme_font_size_override("font_size", 13)
	item_popup_desc_lbl.add_theme_color_override("font_color", Color(0.78, 0.82, 0.88, 0.92))
	ip_v.add_child(item_popup_desc_lbl)
	add_child(item_popup_card)

	resized.connect(_on_resized)


static func _make_bg_rect() -> TextureRect:
	var r: TextureRect = TextureRect.new()
	r.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	r.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	r.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_COVERED
	r.mouse_filter = Control.MOUSE_FILTER_IGNORE
	return r


func _process(delta: float) -> void:
	if not is_visible_in_tree():
		return
	var vp: Vector2 = _vp_size()
	camera_rig.pivot_offset = vp * 0.5
	if _weather_remaining > 0.:
		_weather_remaining -= delta
		if _weather_remaining <= 0.:
			weather_particles.emitting = false
			_weather_id = ""
	var zoom: float = CAMERA_REST_ZOOM
	if _camera_push_remaining > 0.0:
		zoom = _camera_push_zoom
		_camera_push_remaining -= delta
	var camera_weight: float = _damping_weight(delta, 3.2 / 60.0)
	_cam_cur_zoom = lerpf(_cam_cur_zoom, zoom, camera_weight)
	_cam_cur_x = lerpf(_cam_cur_x, _cam_target_x, camera_weight)
	camera_rig.scale = Vector2(_cam_cur_zoom, _cam_cur_zoom)
	camera_rig.position = Vector2(_cam_cur_x, 0.0) + _shake_offset

	var has_focus: bool = slots_by_char.has(_last_focused_cid)
	var scale_weight: float = _damping_weight(delta, 6.0 / 60.0)
	var tint_weight: float = _damping_weight(delta, 7.0 / 60.0)
	for cid in slots_by_char.keys():
		var node: Control = slots_by_char[cid]
		if is_instance_valid(node) and node.has_node("BreathPivot"):
			var bp: Control = node.get_node("BreathPivot")
			var is_focused: bool = (not has_focus) or (cid == _last_focused_cid)
			var focus_scale: float = SPEAKER_FOCUS_SCALE if _speaker_motion_enabled and cid == _last_focused_cid else 1.0
			bp.scale = bp.scale.lerp(Vector2.ONE * focus_scale, scale_weight)
			node.z_index = 0 if node.scale.x < 1.0 else (2 if has_focus and is_focused else 1)
			var st_b: Dictionary = stage_state.get(cid, {})
			if not bool(st_b.get("backstage", false)) and bp.has_node("Sprite"):
				var spr_n: TextureRect = bp.get_node("Sprite")
				var env_tint: Color = Color.WHITE.lerp(current_tint, 0.42)
				env_tint = env_tint.darkened(clampf(1.0 - node.scale.x, 0, 0.22))
				var target_mod: Color = env_tint if is_focused else Color(env_tint.r * 0.66, env_tint.g * 0.68, env_tint.b * 0.75, 1.0)
				spr_n.self_modulate = spr_n.self_modulate.lerp(target_mod, tint_weight)
	_position_head_bubble()
	head_bubble.advance_motion(delta)


static func _damping_weight(delta: float, weight_at_60_fps: float) -> float:
	# 将 60 FPS 的单帧平滑系数换算为当前实际经过的时间。
	return 1.0 - pow(1.0 - weight_at_60_fps, delta * 60.0)


func _on_resized() -> void:
	var vp: Vector2 = _vp_size()
	camera_rig.pivot_offset = vp * 0.5
	weather_particles.position = Vector2(vp.x * 0.5, -16.0)
	weather_particles.emission_rect_extents = Vector2(vp.x * 0.6, 8.0)
	if is_instance_valid(item_popup_card) and item_popup_card.visible:
		var cw: float = maxf(380.0, item_popup_card.size.x)
		item_popup_card.position = Vector2((vp.x - cw) * 0.5, vp.y * 0.16)
	_reposition_all_characters()


func _vp_size() -> Vector2:
	return size if (size.x > 32.0 and size.y > 32.0) else Vector2(1600.0, 900.0)


func bind_package(p_loader: Node, p_pkg: Dictionary) -> void:
	loader = p_loader
	pkg = p_pkg
	var extensions: Variant = pkg.get("manifest", {}).get("extensions")
	var plan: Variant = extensions.get("asset_plan") if extensions is Dictionary else null
	var specs: Variant = plan.get("flipbooks") if plan is Dictionary else null
	_flipbook_specs = specs if specs is Dictionary else {}
	_portrait_fx_anchors.clear()
	clear_stage()


func clear_stage(dissolve_seconds: float = 0.0, retained: Array[String] = []) -> void:
	if is_instance_valid(_outgoing_shot):
		_outgoing_shot.hide()
		_outgoing_shot.queue_free()
	_outgoing_shot = null
	if background_transitions_enabled and dissolve_seconds > 0.0 and bg_front.texture != null:
		var outgoing := Control.new()
		char_layer.add_sibling(outgoing)
		outgoing.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
		outgoing.mouse_filter = Control.MOUSE_FILTER_IGNORE
		var previous_bg := _make_bg_rect()
		outgoing.add_child(previous_bg)
		previous_bg.texture = bg_front.texture
		previous_bg.modulate = bg_front.modulate
		for portrait in char_layer.get_children():
			portrait.reparent(outgoing)
		_outgoing_shot = outgoing
		var fade := outgoing.create_tween()
		fade.tween_property(outgoing, "modulate:a", 0.0, dissolve_seconds)
		fade.tween_callback(outgoing.queue_free)
	hide_head_bubble()
	dismiss_item_popup(true)
	set_event_cg_mode(false, true)
	for cid in slots_by_char.keys():
		if cid not in retained:
			slots_by_char.erase(cid)
			stage_state.erase(cid)
	for child in char_layer.get_children():
		if child in slots_by_char.values():
			continue
		char_layer.remove_child(child)
		child.queue_free()
	for layer in [_ground_fx_layer, _flipbook_layer]:
		for child in layer.get_children():
			layer.remove_child(child)
			child.queue_free()
	for tk in _move_tweens.keys():
		if tk not in retained:
			_stop_move(tk)
	_last_focused_cid = ""
	set_camera_focus("")
	_stop_camera_effects()
	_weather_id = ""
	think_mask.visible = false
	weather_particles.emitting = false


func _stop_camera_effects() -> void:
	_camera_push_remaining = 0.0
	if _flash:
		_flash.kill()
	if _shake:
		_shake.kill()
	_shake_offset = Vector2.ZERO
	flash_overlay.visible = false


func set_reduced_effects(reduced: bool) -> void:
	if reduced:
		_stop_camera_effects()
		for node in slots_by_char.values():
			if is_instance_valid(node):
				_stop_shake(node.get_node("BreathPivot"))
	for layer in [_ground_fx_layer, _flipbook_layer]:
		for child in layer.get_children():
			if child is StageFX:
				child.set_reduced(reduced)
			elif reduced:
				child.hide()
	if not _weather_id.is_empty() and plugin_host != null and plugin_host.particle_presets.has(_weather_id):
		_start_weather(plugin_host.particle_presets[_weather_id], _weather_strength * (.2 if reduced else 1.0))


static func _slot_ratio_x(pos: String) -> float:
	return float(Presentation.SLOT_POSITIONS_X.get(pos, 0.50))


func _safe_16_9_rect() -> Rect2:
	var vp: Vector2 = _vp_size()
	if not constrain_slots_to_16_9:
		return Rect2(Vector2.ZERO, vp)
	var target_ratio: float = 16.0 / 9.0
	var cur_ratio: float = vp.x / maxf(1.0, vp.y)
	if absf(cur_ratio - target_ratio) <= 0.02:
		return Rect2(Vector2.ZERO, vp)
	if cur_ratio > target_ratio:
		var sw: float = vp.y * target_ratio
		return Rect2(Vector2((vp.x - sw) * 0.5, 0.0), Vector2(sw, vp.y))
	else:
		var sh: float = vp.x / target_ratio
		return Rect2(Vector2(0.0, (vp.y - sh) * 0.5), Vector2(vp.x, sh))


func _slot_size() -> Vector2:
	var sr: Rect2 = _safe_16_9_rect()
	return Vector2(sr.size.x * SLOT_W_RATIO, sr.size.y * (0.56 if _wide_framing else SLOT_H_RATIO))


func _slot_target_pos(pos_code: String, step_offset_x: float = 0.0, point: Dictionary = {}) -> Vector2:
	var sr: Rect2 = _safe_16_9_rect()
	var sz: Vector2 = _slot_size()
	var rx := float(point.get("x", _slot_ratio_x(pos_code)))
	if not is_zero_approx(step_offset_x):
		# Keep a step from covering a neighbour's face. Preserve the saved action.
		for other in stage_state.values():
			if other.get("backstage") or other.position == pos_code:
				continue
			var gap := float(other.get("placement", {}).get("x", _slot_ratio_x(other.position))) - rx
			if gap * step_offset_x > 0 and absf(gap - step_offset_x) < 0.10:
				step_offset_x = 0.0
				break
	rx += step_offset_x
	var baseline: float = STAGE_FLOOR_RATIO if _wide_framing else 1.0 - SLOT_BOTTOM_RATIO
	baseline -= 0.065 * float(point.get("depth", 0.0))
	return sr.position + sr.size * Vector2(rx, baseline) - Vector2(sz.x * 0.5, sz.y)


var ui_vignette: float = 0.35
var ui_grain: float = 0.0
var _grain_rect: TextureRect = null


func apply_ui_atmosphere(vignette_strength: float, grain_strength: float) -> void:
	ui_vignette = clampf(vignette_strength, 0.0, 1.0)
	ui_grain = clampf(grain_strength, 0.0, 1.0)
	vignette_rect.modulate.a = clampf(ui_vignette / 0.35, 0.0, 2.0)
	if ui_grain <= 0.0:
		if _grain_rect != null:
			_grain_rect.visible = false
		return
	if _grain_rect == null:
		var noise: FastNoiseLite = FastNoiseLite.new()
		noise.noise_type = FastNoiseLite.TYPE_CELLULAR
		noise.frequency = 0.9
		var tex: NoiseTexture2D = NoiseTexture2D.new()
		tex.noise = noise
		tex.width = 256
		tex.height = 256
		tex.seamless = true
		_grain_rect = TextureRect.new()
		_grain_rect.texture = tex
		_grain_rect.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
		_grain_rect.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		_grain_rect.stretch_mode = TextureRect.STRETCH_TILE
		_grain_rect.mouse_filter = Control.MOUSE_FILTER_IGNORE
		add_child(_grain_rect)
	_grain_rect.visible = true
	_grain_rect.modulate = Color(1, 1, 1, ui_grain * 0.22)


func apply_scene_atmosphere(scene: Dictionary) -> void:
	_atmosphere = {"time_of_day": scene.get("time_of_day", "unknown"),
		"weather": scene.get("weather", "unknown"), "timeline": scene.get("timeline", "present")}
	var extensions: Variant = scene.get("extensions")
	_wide_framing = extensions is Dictionary and extensions.get("n2s.stage_framing") == "wide"
	_update_lighting(false)
	var wea: String = str(scene.get("weather", "unknown"))
	for kind in ["rain", "downpour", "snow"]:
		apply_visual_effect(kind, "stop", {})
	if wea == "rain" or wea == "heavy_rain":
		apply_visual_effect("rain", "start", {"intensity": 0.85 if wea == "heavy_rain" else 0.48})
	elif wea == "snow":
		apply_visual_effect("snow", "start", {"intensity": 0.58})


func get_atmosphere() -> Dictionary:
	return _atmosphere.duplicate()


func change_time_of_day(period: String, animate: bool) -> bool:
	if period == _atmosphere.get("time_of_day"):
		return false
	_atmosphere["time_of_day"] = period
	var alternative := _resolve_background_id(current_bg_id)
	if not current_bg_id.is_empty() and alternative != _front_art:
		set_background(current_bg_id, 0.4 if animate else 0.0)
		_update_lighting(false)
	else:
		_update_lighting(animate)
	return true


func _update_lighting(animate: bool) -> void:
	if _lighting_tween != null and _lighting_tween.is_running():
		_lighting_tween.kill()
	current_tint = Lighting.tint(_atmosphere, pkg)
	var front := Lighting.tint(_atmosphere, pkg, _front_art, _front_exact)
	var back := Lighting.tint(_atmosphere, pkg, _back_art, _back_exact)
	if animate and not UITheme.reduce_motion:
		var from_front := bg_front.modulate
		var from_back := bg_back.modulate
		_lighting_tween = create_tween()
		_lighting_tween.tween_method(func(progress: float) -> void:
			_set_background_tints(from_front.lerp(front, progress), from_back.lerp(back, progress))
		, 0.0, 1.0, 0.45)
	else:
		_set_background_tints(front, back)
	var tod: String = _atmosphere["time_of_day"]
	var tl: String = _atmosphere["timeline"]
	var vignette := Color(0.02, 0.03, 0.06, 0.54)
	if tl == "flashback":
		vignette = Color(0.18, 0.12, 0.05, 0.58)
	elif tod in ["night", "late_night"]:
		vignette = Color(0.01, 0.02, 0.08, 0.70)
	elif tod == "dusk":
		vignette = Color(0.16, 0.07, 0.04, 0.58)
	vignette_rect.texture = VNStyleScript.make_vignette_texture(vignette)


func _set_background_tints(front: Color, back: Color) -> void:
	bg_front.modulate = Color(front, bg_front.modulate.a)
	bg_back.modulate = Color(back, bg_back.modulate.a)


func _resolve_background_id(asset_id: String) -> String:
	var assets: Dictionary = pkg.get("assets_by_id", {})
	var variants: Variant = assets.get(asset_id, {}).get("extensions", {}).get(Lighting.VARIANTS)
	return Lighting.variant_asset(assets, asset_id, str(_atmosphere.get("time_of_day", "unknown")), variants)


func _load_rule_mask_tex(mask_name: String) -> Texture2D:
	if _mask_tex_cache.has(mask_name):
		return _mask_tex_cache[mask_name]
	if plugin_host == null or not plugin_host.transition_masks.has(mask_name):
		return null
	var mpath: String = str(plugin_host.transition_masks[mask_name])
	if not FileAccess.file_exists(mpath):
		return null
	var img: Image = Image.load_from_file(mpath)
	if img == null or img.is_empty():
		return null
	var mtex: ImageTexture = ImageTexture.create_from_image(img)
	_mask_tex_cache[mask_name] = mtex
	return mtex


func finish_background_transition() -> void:
	if _background_tween == null:
		return
	if _background_tween.is_valid():
		_background_tween.custom_step(INF)
		_background_tween.kill()
	bg_back.texture = null
	_background_tween = null


func set_background(asset_id: String, duration: float = 0.45, trans_type: String = "fade", scene_entry: bool = false) -> void:
	current_bg_id = asset_id
	if loader == null:
		return
	var actual := _resolve_background_id(asset_id)
	var tex: Texture2D = loader.load_texture_by_asset_id(pkg, actual)
	if tex == null and actual != asset_id:
		actual = asset_id
		tex = loader.load_texture_by_asset_id(pkg, actual)
	if tex == null:
		return
	finish_background_transition()
	var same_entry_art := scene_entry and actual == _front_art
	if _lighting_tween != null and _lighting_tween.is_running():
		_lighting_tween.kill()
	_back_art = _front_art
	_back_exact = _front_exact
	_front_art = actual
	_front_exact = actual != asset_id
	var front_tint := Lighting.tint(_atmosphere, pkg, _front_art, _front_exact)
	bg_front.material = null
	if bg_front.texture == null or not background_transitions_enabled or same_entry_art or duration <= 0.02 or trans_type in ["cut", "instant", "none"]:
		bg_back.texture = null
		bg_front.texture = tex
		bg_front.modulate = front_tint
		return

	var shader_modes: Dictionary = {
		"fade_black": 1, "fade_white": 2, "dissolve": 3, "wipe_lr": 4, "wipe_rl": 5
	}
	var mask_tex: Texture2D = _load_rule_mask_tex(trans_type)
	if trans_type == "ink_wipe" and mask_tex == null:
		apply_visual_effect("ink_bloom", "trigger", {"duration": duration}, UITheme.reduce_motion)
	if shader_modes.has(trans_type) or mask_tex != null:
		var old_tex: Texture2D = bg_front.texture
		bg_back.texture = null
		var mat: ShaderMaterial = ShaderMaterial.new()
		mat.shader = TransitionsShader
		mat.set_shader_parameter("mode", 6 if mask_tex != null else int(shader_modes[trans_type]))
		mat.set_shader_parameter("target_tex", tex)
		if mask_tex != null:
			mat.set_shader_parameter("mask_tex", mask_tex)
		mat.set_shader_parameter("progress", 0.0)
		bg_front.texture = old_tex
		bg_front.modulate = front_tint
		bg_front.material = mat
		_background_tween = create_tween()
		_background_tween.tween_method(func(v: float) -> void: mat.set_shader_parameter("progress", v), 0.0, 1.0, clampf(duration, 0.08, 1.6))
		_background_tween.tween_callback(func() -> void:
			bg_front.material = null
			bg_front.texture = tex
		)
		return

	bg_back.texture = bg_front.texture
	bg_back.modulate = Lighting.tint(_atmosphere, pkg, _back_art, _back_exact)
	bg_front.texture = tex
	bg_front.modulate = Color(front_tint, 0.0)
	_background_tween = create_tween()
	_background_tween.tween_property(bg_front, "modulate:a", 1.0, clampf(duration, 0.05, 1.2))


func set_think_mask(enabled: bool) -> void:
	think_mask.visible = enabled


func set_speaker_motion_enabled(enabled: bool) -> void:
	if _speaker_motion_enabled == enabled:
		return
	_speaker_motion_enabled = enabled
	set_camera_focus(_camera_focus_cid)


func set_camera_focus(focus_cid: String) -> void:
	_camera_focus_cid = focus_cid
	var st: Dictionary = stage_state.get(focus_cid, {})
	if _speaker_motion_enabled and Direction.visible_actor(stage_state, focus_cid):
		var rx: float = float(st.get("placement", {}).get("x", _slot_ratio_x(str(st.get("position", "M"))))) + float(st.get("step_offset_x", 0.0))
		_cam_target_x = clampf((0.5 - rx) * 28.0, -18.0, 18.0)
	else:
		_cam_target_x = 0.0


func _ensure_char_node(cid: String) -> Control:
	if slots_by_char.has(cid) and is_instance_valid(slots_by_char[cid]):
		return slots_by_char[cid]
	var sz: Vector2 = _slot_size()
	var wrap: Control = Control.new()
	wrap.mouse_filter = Control.MOUSE_FILTER_IGNORE
	wrap.size = sz
	wrap.pivot_offset = Vector2(sz.x * 0.5, sz.y * 0.92)

	var bp: Control = Control.new()
	bp.name = "BreathPivot"
	bp.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	bp.mouse_filter = Control.MOUSE_FILTER_IGNORE
	wrap.add_child(bp)

	var ghost: TextureRect = TextureRect.new()
	ghost.name = "GhostSprite"
	ghost.visible = false
	ghost.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	ghost.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	ghost.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	ghost.mouse_filter = Control.MOUSE_FILTER_IGNORE
	bp.add_child(ghost)

	var spr: TextureRect = TextureRect.new()
	spr.name = "Sprite"
	spr.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	spr.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	spr.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	spr.mouse_filter = Control.MOUSE_FILTER_IGNORE
	bp.add_child(spr)

	if plugin_host != null and plugin_host.portrait_renderer != null:
		var pr_obj: Object = plugin_host.portrait_renderer
		if pr_obj.has_method("create_portrait_node"):
			var custom_n: Variant = pr_obj.call("create_portrait_node", cid, pkg)
			if custom_n is Control:
				(custom_n as Control).name = "CustomPortrait"
				(custom_n as Control).set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
				bp.add_child(custom_n)
				spr.visible = false
	char_layer.add_child(wrap)
	slots_by_char[cid] = wrap
	return wrap


func _face(sprite: TextureRect, left: bool, animate: bool) -> void:
	var flipped := left != _portrait_native_left(sprite.texture)
	var active: Tween = sprite.get_meta("turn", null) if sprite.has_meta("turn") else null
	if active and active.is_valid():
		active.kill()
	sprite.scale.x = 1.0
	if not animate or UITheme.reduce_motion or sprite.flip_h == flipped:
		sprite.flip_h = flipped
		return
	sprite.pivot_offset = sprite.size * 0.5
	var turn := sprite.create_tween().set_trans(Tween.TRANS_SINE)
	sprite.set_meta("turn", turn)
	turn.tween_property(sprite, "scale:x", 0.55, 0.10).set_ease(Tween.EASE_IN)
	turn.tween_callback(func() -> void: sprite.flip_h = flipped)
	turn.tween_property(sprite, "scale:x", 1.0, 0.12).set_ease(Tween.EASE_OUT)


func _swap_sprite_texture(node: Control, new_tex: Texture2D, flip_left: bool, crossfade: bool = false, turn: bool = false) -> void:
	var bp: Control = node.get_node("BreathPivot")
	var spr: TextureRect = bp.get_node("Sprite")
	var ghost: TextureRect = bp.get_node("GhostSprite")
	if crossfade and spr.texture != null and new_tex != null and spr.texture != new_tex:
		ghost.texture = spr.texture
		ghost.flip_h = spr.flip_h
		ghost.self_modulate = spr.self_modulate
		ghost.modulate = spr.modulate
		ghost.visible = true
		var gtw: Tween = ghost.create_tween()
		gtw.tween_property(ghost, "modulate:a", 0.0, 0.16)
		gtw.tween_callback(func() -> void:
			if is_instance_valid(ghost):
				ghost.visible = false
		)
	else:
		ghost.visible = false
	spr.texture = new_tex
	_face(spr, flip_left, turn)
	if new_tex != null:
		var is_pixel_art: bool = (new_tex.get_width() <= 160 or new_tex.get_height() <= 160)
		var tf: int = CanvasItem.TEXTURE_FILTER_NEAREST if is_pixel_art else CanvasItem.TEXTURE_FILTER_LINEAR
		spr.texture_filter = tf
		ghost.texture_filter = tf


func _layout_slot_children(node: Control, cid: String) -> void:
	var sz: Vector2 = _slot_size()
	node.size = sz
	node.pivot_offset = Vector2(sz.x * 0.5, sz.y * 0.92)
	var bp: Control = node.get_node("BreathPivot")
	var st_cur: Dictionary = stage_state.get(cid, {})
	var sm: Dictionary = {}
	if loader != null and not bool(st_cur.get("backstage", false)) and loader.has_method("resolve_portrait_metrics"):
		sm = loader.resolve_portrait_metrics(
			pkg, cid, str(st_cur.get("expression", "neutral")), str(st_cur.get("variant", "default"))
		)
	var v_scale: float = clampf(float(sm.get("visual_scale", 1.0)), 0.75, 1.25)
	var bot_pct: float = clampf(float(sm.get("bottom_offset_pct", 0.0)), 0.0, 35.0)
	var spr_w: float = sz.x * v_scale
	var spr_h: float = sz.y * v_scale
	var spr_pos: Vector2 = Vector2((sz.x - spr_w) * 0.5, sz.y - spr_h + (bot_pct / 100.0) * spr_h)
	for s_name in ["Sprite", "GhostSprite"]:
		if bp.has_node(s_name):
			var s_rect: TextureRect = bp.get_node(s_name)
			s_rect.set_anchors_preset(Control.PRESET_TOP_LEFT)
			s_rect.position = spr_pos
			s_rect.size = Vector2(spr_w, spr_h)
	var sprite: TextureRect = bp.get_node("Sprite")
	# 焦点缩放以等比绘制后的立绘底边为支点。
	var drawn_height: float = _portrait_drawn_size(sprite).y
	bp.pivot_offset = spr_pos + Vector2(spr_w * 0.5, (spr_h + drawn_height) * 0.5)


func show_or_update_character(
	cid: String, pos_code: String, expr: String, variant: String,
	facing: String, backstage: bool, from_pos: String = "", trans_type: String = "fade", dur: float = 0.25,
	anonymous: bool = false, point: Variant = null
) -> void:
	if cid == "" or loader == null:
		return
	var prev: Dictionary = stage_state.get(cid, {})
	var previous_pos: String = str(prev.get("position", "M"))
	var final_pos: String = pos_code if pos_code != "" else previous_pos
	var placement := Presentation.placement(prev, final_pos, point)
	var slot_changed: bool = final_pos != previous_pos or placement != prev.get("placement", {}) or (point != null and prev.get("step_offset_x", 0.0) != 0.0)
	var step_offset_x: float = 0.0 if slot_changed else float(prev.get("step_offset_x", 0.0))
	var final_expr: String = expr if expr != "" else str(prev.get("expression", "neutral"))
	var final_var: String = "default" if anonymous else (variant if variant != "" else str(prev.get("variant", "default")))
	var final_facing: String = facing if facing != "" else str(prev.get("facing", "right"))
	stage_state[cid] = {
		"position": final_pos, "expression": final_expr, "variant": final_var,
		"placement": placement,
		"facing": final_facing, "backstage": backstage, "step_offset_x": step_offset_x,
		"anonymous": anonymous or backstage,
	}
	var is_new: bool = not slots_by_char.has(cid) or not is_instance_valid(slots_by_char.get(cid))
	var node: Control = _ensure_char_node(cid)
	var in_frame := Direction.visible_actor(stage_state, cid)
	var leaving := not in_frame and not backstage and not is_new and node.visible and slot_changed and trans_type == "slide" and dur > 0.02
	node.visible = in_frame or leaving
	if not in_frame:
		if cid == _bubble_cid:
			hide_head_bubble()
		if cid == _camera_focus_cid:
			set_camera_focus("")
		if cid == _last_focused_cid:
			_last_focused_cid = ""
	var bp: Control = node.get_node("BreathPivot")
	var spr: TextureRect = bp.get_node("Sprite")
	var prev_var: String = str(prev.get("variant", "default"))
	var new_tex: Texture2D = null if backstage else loader.resolve_portrait_texture(pkg, cid, final_expr, final_var, anonymous)
	var turn: bool = not is_new and not slot_changed and final_facing != prev.get("facing") and trans_type == "slide" and dur > 0.02
	_swap_sprite_texture(node, new_tex, final_facing == "left", not is_new and prev_var != final_var, turn)
	if not backstage and bp.has_node("CustomPortrait") and plugin_host != null and plugin_host.portrait_renderer != null:
		var pr_u: Object = plugin_host.portrait_renderer
		if pr_u.has_method("update_portrait_node"):
			pr_u.call("update_portrait_node", bp.get_node("CustomPortrait"), cid, final_expr, final_var, final_facing == "left")
	spr.self_modulate = Color.WHITE
	_layout_slot_children(node, cid)
	if not is_new and not slot_changed:
		return

	var dst: Vector2 = _slot_target_pos(final_pos, step_offset_x, placement)
	var target_scale := 1.0 - 0.22 * float(placement.get("depth", 0.0))
	var start_scale := node.scale.x
	var is_instant: bool = (trans_type in ["instant", "cut", "none", ""] or dur <= 0.02)
	_stop_move(cid)
	node.scale = Vector2.ONE * target_scale
	if is_instant:
		node.position = dst
		node.modulate = Color(1.0, 1.0, 1.0, 1.0)
	else:
		if is_new:
			var start_code: String = from_pos if from_pos != "" else (("SL" if _slot_ratio_x(final_pos) < 0.5 else "SR") if trans_type == "slide" else final_pos)
			node.position = dst if start_code == final_pos else _slot_target_pos(start_code)
			node.modulate = Color(1.0, 1.0, 1.0, 0.0)
		var tw: Tween = node.create_tween().set_parallel(true)
		_move_tweens[cid] = tw
		if slot_changed and not is_new and trans_type == "slide":
			var behind := false
			for other in stage_state:
				if other != cid and not stage_state[other].backstage and stage_state[other].position == final_pos:
					behind = true
					char_layer.move_child(node, 0)
					break
			var start := node.position
			var walk_left := dst.x < start.x
			node.scale = Vector2.ONE * start_scale
			if not is_equal_approx(dst.x, start.x):
				spr.flip_h = walk_left != _portrait_native_left(spr.texture)
			tw.tween_method(func(t: float) -> void:
				var travel := smoothstep(0.1 if behind else 0.04, 0.92, t)
				node.position = start.lerp(dst, travel)
				node.scale = Vector2.ONE * lerpf(start_scale, target_scale, travel)
				if behind:
					# 先向后让一步，交错后再回到原来的景深。
					var depth := smoothstep(0.0, 0.32, t) * (1.0 - smoothstep(0.68, 1.0, t))
					node.scale *= 1.0 - 0.14 * depth
					node.position.y -= node.size.y * 0.065 * depth
				if t >= 0.92:
					spr.flip_h = (stage_state[cid].facing == "left") != _portrait_native_left(spr.texture)
			, 0.0, 1.0, dur)
		else:
			tw.tween_property(node, "position", dst, maxf(0.08, dur)).set_trans(Tween.TRANS_QUAD).set_ease(Tween.EASE_IN_OUT)
		tw.tween_property(node, "modulate:a", 0.0 if leaving else 1.0, maxf(0.08, dur))
		if leaving:
			tw.chain().tween_callback(node.hide)


func _stop_move(cid: String) -> void:
	var tween: Tween = _move_tweens.get(cid)
	if tween != null and tween.is_valid():
		tween.kill()
		if slots_by_char.has(cid) and stage_state.has(cid):
			var node: Control = slots_by_char[cid]
			node.scale = Vector2.ONE * (1.0 - 0.22 * float(stage_state[cid].get("placement", {}).get("depth", 0.0)))
			var spr: TextureRect = node.get_node("BreathPivot/Sprite")
			spr.flip_h = (stage_state[cid].facing == "left") != _portrait_native_left(spr.texture)
	_move_tweens.erase(cid)


static func _entry_pace(steps: Array, i: int) -> float:
	var start := float(steps[i - 1].progress) if i > 0 else 0.0
	return (float(steps[i].progress) - start) / float(steps[i].duration_ms)


static func _entry_join_speed(steps: Array, i: int) -> float:
	var incoming := _entry_pace(steps, i)
	var outgoing := _entry_pace(steps, i + 1)
	var arrival: String = str(steps[i].get("arrival", "pass"))
	if incoming <= 0.0 or outgoing <= 0.0 or arrival == "stop":
		return 0.0
	if arrival == "slow":
		return 0.5 * minf(incoming, outgoing)
	return 2.0 * incoming * outgoing / (incoming + outgoing)


static func _entry_fraction(steps: Array, i: int, t: float) -> float:
	var step: Dictionary = steps[i]
	var easing := str(step.get("easing", "ease_in_out"))
	var pace := _entry_pace(steps, i)
	if pace <= 0.0:
		return 0.0
	var start_slope := 0.0
	if i > 0:
		start_slope = _entry_join_speed(steps, i - 1) / pace
	elif easing == "ease_out":
		start_slope = 2.0
	elif easing == "linear":
		start_slope = 1.0
	var end_slope := _entry_join_speed(steps, i) / pace if i + 1 < steps.size() else 0.0
	if (steps.size() == 1 and step.get("arrival") == null) or (start_slope == 0.0 and end_slope == 0.0 and easing == "ease_in_out"):
		match easing:
			"linear": return t
			"ease_in": return t * t
			"ease_out": return 1.0 - (1.0 - t) ** 2
			_: return 2.0 * t * t if t < 0.5 else 1.0 - 2.0 * (1.0 - t) ** 2
	# Shift the middle of the beat while preserving both endpoint derivatives.
	var offset := (t * (1.0 - t)) ** 2
	if easing == "ease_in":
		t -= offset
	elif easing == "ease_out":
		t += offset
	# Normalize the shared boundary speeds to this beat for cubic Hermite interpolation.
	var u := 1.0 - t
	return t * t * (3.0 - 2.0 * t) + start_slope * t * u * u - end_slope * t * t * u


func space_routes(routes: Dictionary) -> void:
	# 同侧队列在画外也保持站位间距，不改写导演指定的停顿和时长。
	var farthest := {}
	for cid in routes:
		var route: Dictionary = routes[cid]
		var side: String = route.motion.get("destination" if route.departing else "origin", "")
		if side not in ["left", "right"]:
			continue
		var x := float(stage_state[cid].get("placement", {}).get("x", _slot_ratio_x(stage_state[cid].position)))
		var distance := x if side == "left" else 1.0 - x
		farthest[side] = maxf(farthest.get(side, 0.0), distance)
		route.spacing = distance
	for route in routes.values():
		if route.has("spacing"):
			var side: String = route.motion["destination" if route.departing else "origin"]
			route.spacing = farthest[side] - route.spacing


func draw_entrance(cid: String, motion: Dictionary, elapsed_ms: float, settled: bool, departing: bool = false, spacing: float = 0.0) -> void:
	var node: Control = slots_by_char.get(cid)
	if not is_instance_valid(node) or not stage_state.has(cid):
		return
	if departing and settled:
		hide_character(cid, "", "instant", 0.0)
		return
	var st: Dictionary = stage_state[cid]
	var dst := _slot_target_pos(st.position, st.step_offset_x, st.get("placement", {}))
	var origin := str(motion.get("destination" if departing else "origin", "left"))
	var facing := str(st.facing)
	var point := dst
	if not settled:
		var start := dst
		match origin:
			"left":
				start.x = -node.size.x - spacing * _safe_16_9_rect().size.x
				facing = "left" if departing else "right"
			"right":
				start.x = size.x + spacing * _safe_16_9_rect().size.x
				facing = "right" if departing else "left"
			"top": start.y = -node.size.y
			"bottom": start.y = size.y
		var previous := 0.0
		for i in motion.steps.size():
			var step: Dictionary = motion.steps[i]
			if step.get("facing") is String:
				facing = step.facing
			var duration := float(step.duration_ms)
			var target := float(step.progress)
			if elapsed_ms < duration:
				var t := _entry_fraction(motion.steps, i, clampf(elapsed_ms / duration, 0.0, 1.0))
				var progress := lerpf(previous, target, t)
				point = dst.lerp(start, progress) if departing else start.lerp(dst, progress)
				if motion.get("arc", false) and not UITheme.reduce_motion:
					point.y -= 4.0 * progress * (1.0 - progress) * 0.2 * size.y
				break
			elapsed_ms -= duration
			previous = target
	node.position = point
	var sprite: TextureRect = node.get_node("BreathPivot/Sprite")
	sprite.flip_h = (facing == "left") != _portrait_native_left(sprite.texture)


func hide_character(cid: String, to_pos: String = "", trans_type: String = "fade", dur: float = 0.25) -> void:
	if cid == _bubble_cid:
		hide_head_bubble()
	_stop_move(cid)
	stage_state.erase(cid)
	if _last_focused_cid == cid:
		_last_focused_cid = ""
	if not slots_by_char.has(cid) or not is_instance_valid(slots_by_char[cid]):
		return
	var node: Control = slots_by_char[cid]
	slots_by_char.erase(cid)
	if trans_type in ["instant", "cut", "none"] or dur <= 0.0:
		node.hide()
		node.queue_free()
		return
	var dst: Vector2 = node.position
	if to_pos != "":
		dst = _slot_target_pos(to_pos)
	elif trans_type == "drop":
		dst = node.position + Vector2(0, _vp_size().y * 0.22)
	var tw: Tween = node.create_tween().set_parallel(true)
	tw.tween_property(node, "position", dst, maxf(0.05, dur))
	tw.tween_property(node, "modulate:a", 0.0, maxf(0.05, dur))
	tw.chain().tween_callback(func() -> void:
		if is_instance_valid(node):
			node.queue_free()
	)


func set_character_expression(cid: String, expression: String) -> void:
	var node: Control = slots_by_char.get(cid)
	if not is_instance_valid(node):
		return
	var st: Dictionary = stage_state[cid]
	if not expression.is_empty() and expression != str(st.get("expression", "")):
		st["expression"] = expression
		var variant: String = str(st.get("variant", "default"))
		var flip_left: bool = str(st.get("facing", "right")) == "left"
		if not bool(st.get("backstage", false)):
			var texture: Texture2D = loader.resolve_portrait_texture(pkg, cid, expression, variant, bool(st.get("anonymous", false)))
			_swap_sprite_texture(node, texture, flip_left)
	_layout_slot_children(node, cid)


func focus_character(focus_cid: String, new_expr: String = "") -> void:
	_last_focused_cid = focus_cid
	# 亮度由 _process 结合环境光平滑调整，避免叠加两次暗化。
	var node: Control = slots_by_char.get(focus_cid)
	if is_instance_valid(node):
		set_character_expression(focus_cid, new_expr)
		char_layer.move_child(node, -1)


func _reset_look(pivot: Control) -> void:
	if pivot.has_meta("look_tween"):
		var look: Tween = pivot.get_meta("look_tween")
		if look.is_valid():
			look.kill()
		pivot.remove_meta("look_tween")
		pivot.rotation = 0.0


func _stop_shake(pivot: Control) -> void:
	if pivot.has_meta("shake_tween"):
		var tween: Tween = pivot.get_meta("shake_tween")
		if tween.is_valid():
			tween.kill()
			pivot.position.x = 0.0
		pivot.remove_meta("shake_tween")


func play_action(cid: String, act: String, silent: bool = false, intensity: String = "normal") -> void:
	if cid == "" or act == "" or act == "none" or not slots_by_char.has(cid):
		return
	var node: Control = slots_by_char[cid]
	if not is_instance_valid(node):
		return
	if silent and act not in ["turn_away", "step_forward", "step_back"]:
		return
	var st: Dictionary = stage_state.get(cid, {})
	var bp: Control = node.get_node("BreathPivot")
	var spr: TextureRect = bp.get_node("Sprite")
	if act == "turn_away":
		var nf: String = "left" if str(st.get("facing", "right")) == "right" else "right"
		st["facing"] = nf
		stage_state[cid] = st
		_face(spr, nf == "left", not silent)
		return
	var dir_sign: float = -1.0 if str(st.get("facing", "right")) == "left" else 1.0
	var pos_code: String = str(st.get("position", "M"))
	var step_offset_x: float = float(st.get("step_offset_x", 0.0))
	var base_pos: Vector2 = _slot_target_pos(pos_code, step_offset_x, st.get("placement", {}))
	var amplitude := 0.48 if intensity == "restrained" else (1.4 if intensity == "strong" else 1.0)
	var pace := 1.25 if intensity == "restrained" else (0.82 if intensity == "strong" else 1.0)
	if UITheme.reduce_motion:
		amplitude = 0.32
		pace = 1.5
	if act in ["nod", "jump"]:
		if bp.has_meta("vertical_action_tween"):
			var previous_action: Tween = bp.get_meta("vertical_action_tween")
			if previous_action.is_valid():
				previous_action.kill()
		var tw: Tween = bp.create_tween()
		bp.set_meta("vertical_action_tween", tw)
		var is_nod: bool = act == "nod"
		tw.tween_property(bp, "position:y", (11.0 if is_nod else -26.0) * amplitude, (0.10 if is_nod else 0.12) * pace)
		tw.tween_property(bp, "position:y", 0.0, (0.12 if is_nod else 0.14) * pace)
	elif act in ["step_forward", "step_back"]:
		var step: float = (STEP_OFFSET_RATIO if act == "step_forward" else -STEP_OFFSET_RATIO) * dir_sign
		# 迈步设定相对槽位的落点，同一句读档重播时不会再叠一步。
		if is_equal_approx(step, step_offset_x):
			return
		st["step_offset_x"] = step
		_stop_move(cid)
		node.modulate.a = 1.0
		if silent:
			node.position.x = _slot_target_pos(pos_code, step, st.get("placement", {})).x
			return
		var tw: Tween = node.create_tween()
		_move_tweens[cid] = tw
		tw.tween_property(node, "position:x", _slot_target_pos(pos_code, step, st.get("placement", {})).x, 0.24).set_trans(Tween.TRANS_QUAD).set_ease(Tween.EASE_OUT)
	elif act == "look" and not UITheme.reduce_motion:
		_reset_look(bp)
		var look := bp.create_tween().set_trans(Tween.TRANS_SINE).set_ease(Tween.EASE_IN_OUT)
		bp.set_meta("look_tween", look)
		look.tween_property(bp, "rotation_degrees", 0.9 * dir_sign * amplitude, 0.20 * pace)
		look.tween_interval(0.18 * pace)
		look.tween_property(bp, "rotation_degrees", 0.0, 0.24 * pace)
	elif act in ["enter", "rush_in", "give", "leave", "flee", "take"]:
		var dx: float = {
			"enter": 36.0, "rush_in": 36.0, "give": 22.0,
			"leave": -32.0, "flee": -32.0, "take": -16.0,
		}[act]
		var tw: Tween = bp.create_tween()
		bp.set_meta("gesture", tw)
		tw.tween_property(bp, "position:x", dx * dir_sign, 0.16)
		tw.tween_property(bp, "position:x", 0.0, 0.16)
	elif act in ["shake_head", "tremble"]:
		_stop_shake(bp)
		if UITheme.reduce_motion and act == "tremble":
			return
		if UITheme.reduce_motion:
			pace = 3.0
		var tw: Tween = bp.create_tween()
		bp.set_meta("shake_tween", tw)
		tw.tween_property(bp, "position:x", -6.0 * amplitude, 0.05 * pace)
		tw.tween_property(bp, "position:x", 6.0 * amplitude, 0.05 * pace)
		tw.tween_property(bp, "position:x", 0.0, 0.05 * pace)
	elif act == "bow":
		var tw: Tween = bp.create_tween()
		bp.set_meta("gesture", tw)
		tw.tween_property(node, "rotation_degrees", 10.0 * dir_sign * amplitude, 0.16 * pace)
		tw.tween_property(node, "rotation_degrees", 0.0, 0.18 * pace)
	elif act == "sit":
		create_tween().tween_property(node, "position:y", base_pos.y + 32.0, 0.22)
	elif act == "stand":
		create_tween().tween_property(node, "position:y", base_pos.y, 0.20)
	elif act == "fall":
		var tw: Tween = create_tween().set_parallel(true)
		tw.tween_property(node, "position:y", base_pos.y + 90.0, 0.28)
		tw.tween_property(node, "rotation_degrees", 75.0 * dir_sign, 0.28)


func apply_visual_effect(
	effect_name: String, action: String, params: Dictionary, reduce_effects: bool = false
) -> void:
	if action == "stop" or action == "start":
		var replace := [effect_name]
		if action == "start" and effect_name in ["rain", "downpour", "snow"]:
			replace = ["rain", "downpour", "snow"]
		if _weather_id in replace:
			weather_particles.emitting = false
			_weather_id = ""
		for child in _flipbook_layer.get_children():
			if child is StageFX and child.effect in replace:
				child.hide()
				child.queue_free()
	if action == "stop" or (reduce_effects and effect_name in ["camera_push", "screen_shake"]):
		if effect_name == "camera_push":
			_camera_push_remaining = 0.0
		return
	var intensity := clampf(float(params.get("intensity", 0.8)), 0.1, 1.0)
	if action == "trigger" and _play_flipbook(effect_name, params, intensity, reduce_effects):
		return
	var power := intensity * (.2 if reduce_effects else 1.)
	if plugin_host != null and plugin_host.particle_presets.get(effect_name) is Dictionary:
		_weather_id = effect_name
		_weather_strength = intensity
		_weather_remaining = clampf(float(params.get("duration", 0.)), 0., 60.)
		_start_weather(plugin_host.particle_presets[effect_name], power)
	elif effect_name == "camera_push":
		_camera_push_zoom = lerpf(1.015, clampf(float(params.get("zoom", 1.08)), 1.02, 1.3), power)
		_camera_push_remaining = clampf(float(params.get("duration", 1.0)), 0.2, 3.0)
	elif effect_name == "flash":
		if _flash:
			_flash.kill()
		flash_overlay.visible = true
		flash_overlay.color = Color(Color.from_string(str(params.get("color", "white")), Color.WHITE), 0.72 * power)
		_flash = create_tween()
		_flash.tween_property(flash_overlay, "color:a", 0.0, clampf(float(params.get("duration", .2)), .05, 1.))
		_flash.tween_callback(flash_overlay.hide)
	elif effect_name == "screen_shake":
		if _shake:
			_shake.kill()
		var amp := clampf(float(params.get("amplitude", 8.)), 2., 24.) * power
		var step := clampf(float(params.get("duration", .25)), .1, 1.) * .25
		_shake = create_tween()
		for point in [Vector2(-1., .6), Vector2(.85, -.5), Vector2(-.45, .3), Vector2.ZERO]:
			_shake.tween_property(self, "_shake_offset", point*amp, step)
	elif EffectManager.CATALOG.has(effect_name):
		var layer := _ground_fx_layer if effect_name in ["magic_circle", "summon"] else _flipbook_layer
		layer.add_child(StageFX.new(effect_name, params, self, reduce_effects))


func _play_flipbook(effect_name: String, params: Dictionary, intensity: float, reduce_effects: bool) -> bool:
	var raw: Variant = _flipbook_specs.get(effect_name)
	if not raw is Dictionary or not is_instance_valid(loader):
		return false
	for field in ["frames", "fps", "height"]:
		if typeof(raw.get(field)) not in [TYPE_INT, TYPE_FLOAT]:
			return false
	var file: String = str(raw.get("file", ""))
	if not file.begins_with("assets/fx/") or not file.ends_with(".png"):
		return false
	var texture: Texture2D = loader.load_texture_rel(pkg, file)
	return play_flipbook_texture(effect_name, raw, texture, params, intensity, reduce_effects)


func play_flipbook_texture(effect_name: String, raw: Dictionary, texture: Texture2D, params: Dictionary, intensity: float, reduce_effects: bool) -> bool:
	var frames: int = clampi(int(raw.get("frames", 1)), 1, 32)
	if texture == null or texture.get_width() < frames or texture.get_width() % frames != 0:
		return false
	var stage: Rect2 = _safe_16_9_rect()
	var anchor: String = str(raw.get("anchor", "stage"))
	var target_id: String = str(params.get("target", ""))
	var target_point: String = str(params.get("target_point", ""))
	var source_id: String = str(params.get("source", "")) if effect_name == "impact_slash" else ""
	var is_dust: bool = effect_name == "dust_puff"
	var layer: Node2D = _ground_fx_layer if anchor == "feet" and not is_dust else _flipbook_layer
	var point := _fx_point(params, anchor, layer)
	var sprite := Sprite2D.new()
	sprite.texture = texture
	sprite.texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR
	sprite.hframes = frames
	sprite.position = point
	var height: float = clampf(float(raw.get("height", 0.24)), 0.05, 0.8)
	var base_scale: Vector2 = Vector2.ONE * stage.size.y * height / float(texture.get_height())
	if is_dust:
		base_scale *= Vector2(1.65, 0.67)
	sprite.scale = base_scale
	sprite.modulate = Color.from_string(str(raw.get("color", "#FFFFFF")), Color.WHITE)
	var peak: float = sprite.modulate.a * (minf(intensity, 0.25) if reduce_effects else lerpf(0.40, 1.0, intensity))
	sprite.modulate.a = 0.0
	layer.add_child(sprite)
	var puffs: Array[Sprite2D] = []
	if is_dust and frames == 1 and not reduce_effects:
		for side in [-1, 1]:
			var puff := Sprite2D.new()
			puff.texture = texture
			puff.texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR
			puff.scale = Vector2(0.8, 0.72) if side == -1 else Vector2(0.66, 0.64)
			puff.show_behind_parent = true
			sprite.add_child(puff)
			puffs.append(puff)
	var rays: Node2D = _add_hit_rays(sprite, texture.get_height()) if effect_name == "character_hit" and not reduce_effects else null
	var glow: Sprite2D = null
	if not reduce_effects and effect_name in ["impact_slash", "character_hit", "magic_circle"]:
		glow = Sprite2D.new()
		glow.texture = texture
		glow.texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR
		glow.hframes = frames
		glow.scale = Vector2.ONE * 1.06
		glow.self_modulate.a = 0.66
		glow.material = _fx_glow_material
		glow.show_behind_parent = true
		sprite.add_child(glow)

	var duration: float = float(frames) / clampf(float(raw.get("fps", 16.0)), 1.0, 40.0)
	if params.has("duration"):
		duration = clampf(float(params.duration), .05, 6.)
	var travels: bool = source_id != target_id and slots_by_char.has(source_id) and slots_by_char.has(target_id) and anchor == "body"
	var track_target: bool = anchor != "stage" and slots_by_char.has(target_id) and not params.has("x") and not params.has("y")
	var tween: Tween = sprite.create_tween()
	var animate := func(progress: float) -> void:
		if track_target and slots_by_char.has(target_id) and (not is_dust or progress <= 0.30):
			sprite.position = _effect_point(target_id, anchor, layer, target_point)
		if travels and slots_by_char.has(source_id):
			var origin: Vector2 = _effect_point(source_id, anchor, layer, "weapon")
			var path: Vector2 = sprite.position - origin
			sprite.flip_h = path.x < 0.0
			sprite.rotation = atan2(path.y, absf(path.x))
			sprite.position = origin + path * lerpf(0.12, 1.0, smoothstep(0.0, 0.58, progress))
		if is_dust:
			sprite.offset.y = -float(texture.get_height()) * lerpf(0.08, 0.30, progress)
			for i in range(puffs.size()):
				var side: float = -1.0 if i == 0 else 1.0
				puffs[i].position = sprite.offset + Vector2(
					side * texture.get_width() * lerpf(0.10, 0.33, progress),
					texture.get_height() * lerpf(0.03, -0.13, progress)
				)
		if frames == 1:
			sprite.scale = base_scale * lerpf(0.68, 1.23, progress)
		if rays != null:
			rays.scale = Vector2.ONE * lerpf(0.55, 1.65, ease(progress, 0.55))
			rays.modulate.a = 1.0 - smoothstep(0.24, 0.78, progress)
		sprite.frame = mini(int(progress * frames), frames - 1)
		if glow != null:
			glow.frame = sprite.frame
			glow.flip_h = sprite.flip_h
		var fade_from: float = 0.52 if is_dust else (0.38 if frames == 1 else 0.72)
		var rise_to: float = 0.25 if is_dust else 0.10
		sprite.modulate.a = peak * smoothstep(0.0, rise_to, progress) * (1.0 - smoothstep(fade_from, 1.0, progress))
	animate.call(0.0)
	tween.tween_method(animate, 0.0, 1.0, duration)
	tween.tween_callback(sprite.queue_free)
	return true


func _add_hit_rays(sprite: Sprite2D, frame_height: float) -> Node2D:
	var rays := Node2D.new()
	sprite.add_child(rays)
	var taper := Gradient.new()
	taper.set_color(0, Color.WHITE)
	taper.set_color(1, Color(1, 1, 1, 0.0))
	for i in range(10):
		var direction := Vector2.from_angle(float(i) * TAU / 10.0 + sin(float(i) * 3.0) * 0.18)
		var start: float = frame_height * (0.07 + 0.035 * float(i % 3))
		var length: float = frame_height * (0.10 + 0.035 * float(i % 4))
		var ray := Line2D.new()
		ray.width = frame_height * (0.010 + float(i % 2) * 0.004)
		ray.antialiased = true
		ray.gradient = taper
		ray.material = _fx_glow_material
		ray.points = PackedVector2Array([direction * start, direction * (start + length)])
		rays.add_child(ray)
	return rays


func _fx_point(params: Dictionary, anchor: String, layer: Node2D) -> Vector2:
	var stage := _safe_16_9_rect()
	var point := _effect_point(str(params.get("target", "")), anchor, layer, str(params.get("target_point", "")))
	if params.has("x"):
		point.x = stage.position.x + clampf(float(params.x), 0., 1.) * stage.size.x
	if params.has("y"):
		point.y = stage.position.y + clampf(float(params.y), 0., 1.) * stage.size.y
	return point


func _effect_point(cid: String, anchor: String, layer: Node2D, named_point: String = "") -> Vector2:
	var stage: Rect2 = _safe_16_9_rect()
	var point: Vector2 = stage.get_center()
	var floor_y: float = stage.position.y + stage.size.y * STAGE_FLOOR_RATIO
	if anchor == "feet":
		point.y = floor_y
	if anchor != "feet" and anchor != "body":
		return point
	var actor: Control = slots_by_char.get(cid)
	if not is_instance_valid(actor):
		return point
	var portrait: TextureRect = actor.get_node("BreathPivot/Sprite")
	if portrait.texture == null:
		return point
	point = layer.to_local(_portrait_point(portrait, anchor, named_point))
	if anchor == "feet":
		point.y = minf(point.y, floor_y)
	return point


func _portrait_point(portrait: TextureRect, anchor: String, named_point: String = "") -> Vector2:
	var texture: Texture2D = portrait.texture
	if texture == null:
		return portrait.get_global_transform() * (portrait.size * Vector2(0.5, 0.09))
	return _portrait_uv_to_global(portrait, _portrait_fx_uv(texture, anchor, named_point))


static func _portrait_drawn_size(portrait: TextureRect) -> Vector2:
	var texture: Texture2D = portrait.texture
	if texture == null:
		return portrait.size
	return texture.get_size() * minf(portrait.size.x / texture.get_width(), portrait.size.y / texture.get_height())


func _portrait_uv_to_global(portrait: TextureRect, uv: Vector2) -> Vector2:
	var drawn_size: Vector2 = _portrait_drawn_size(portrait)
	if portrait.flip_h:
		uv.x = 1.0 - uv.x
	return portrait.get_global_transform() * ((portrait.size - drawn_size) * 0.5 + drawn_size * uv)


static func _portrait_native_left(texture: Texture2D) -> bool:
	return texture != null and texture.get_meta("portrait_facing", "right") == "left"


static func _authored_portrait_uv(texture: Texture2D, name: String, fallback: Vector2) -> Vector2:
	if name == "" or not texture.has_meta("stage_anchors"):
		return fallback
	var authored: Dictionary = texture.get_meta("stage_anchors")
	var uv: Variant = authored.get(name)
	if uv is Array and uv.size() == 2 and typeof(uv[0]) in [TYPE_INT, TYPE_FLOAT] and typeof(uv[1]) in [TYPE_INT, TYPE_FLOAT]:
		var point := Vector2(float(uv[0]), float(uv[1]))
		if point.is_finite() and point == point.clamp(Vector2.ZERO, Vector2.ONE):
			return point
	return fallback


func _portrait_fx_uv(texture: Texture2D, anchor: String, named_point: String = "") -> Vector2:
	if anchor in ["body", "head"]:
		var point: Vector2 = _authored_portrait_uv(texture, named_point, Vector2.INF)
		if point.is_finite():
			return point
	if not _portrait_fx_anchors.has(texture):
		var img: Image = texture.get_image()
		if img == null or img.is_empty():
			var defaults := {"feet": Vector2(0.5, 1.0), "body": Vector2(0.5, 0.37), "head": Vector2(0.5, 0.09)}
			_portrait_fx_anchors[texture] = defaults
			return defaults[anchor]
		var sample_scale: float = minf(1.0, 192.0 / maxi(img.get_width(), img.get_height()))
		var sample_width: int = maxi(1, roundi(img.get_width() * sample_scale))
		var sample_height: int = maxi(1, roundi(img.get_height() * sample_scale))
		img.resize(sample_width, sample_height, Image.INTERPOLATE_BILINEAR)
		var bounds: Rect2i = img.get_used_rect()
		if not bounds.has_area():
			bounds = Rect2i(Vector2i.ZERO, img.get_size())
		var band_height: int = maxi(1, int(bounds.size.y * 0.125))
		var left: int = bounds.end.x
		var right: int = bounds.position.x - 1
		var bottom: int = bounds.end.y - band_height
		for y in range(bounds.end.y - band_height, bounds.end.y):
			for x in range(bounds.position.x, bounds.end.x):
				if img.get_pixel(x, y).a >= 0.35:
					left = mini(left, x)
					right = maxi(right, x)
					bottom = y + 1
		var feet := Vector2((left + right + 1) * 0.5, bottom) if left <= right else Vector2(bounds.get_center().x, bounds.end.y)
		var chest := Vector2(lerpf(feet.x, bounds.get_center().x, 0.4), bounds.position.y + bounds.size.y * 0.37)
		var head_band := Rect2i(bounds.position, Vector2i(bounds.size.x, band_height))
		var head_pixels: Rect2i = img.get_region(head_band).get_used_rect()
		var head := Vector2(
			head_band.position.x + head_pixels.get_center().x if head_pixels.has_area() else bounds.get_center().x,
			bounds.position.y + bounds.size.y * 0.045
		)
		var sample_size := Vector2(img.get_size())
		var brows: PackedVector2Array = _estimate_brows(img, bounds, head.x)
		_portrait_fx_anchors[texture] = {
			"feet": feet / sample_size, "body": chest / sample_size, "head": head / sample_size,
			"brows": brows,
		}
	return _portrait_fx_anchors[texture][anchor]


static func _estimate_brows(img: Image, bounds: Rect2i, head_x: float) -> PackedVector2Array:
	var y: float = bounds.position.y + bounds.size.y * 0.11
	var band: int = maxi(1, roundi(bounds.size.y * 0.018))
	var left: int = bounds.end.x
	var right: int = bounds.position.x
	for row in range(maxi(bounds.position.y, roundi(y) - band), mini(bounds.end.y, roundi(y) + band + 1)):
		for col in range(bounds.position.x, bounds.end.x):
			if img.get_pixel(col, row).a >= 0.40:
				left = mini(left, col)
				right = maxi(right, col + 1)
	var width: float = float(right - left)
	var max_width: float = minf(bounds.size.x * 0.85, bounds.size.y * 0.42)
	var half: float = minf(bounds.size.x * 0.27, bounds.size.y * 0.125)
	var result := PackedVector2Array([Vector2(head_x - half, y), Vector2(head_x + half, y)])
	if width >= 2.0 and width <= max_width:
		result = PackedVector2Array([Vector2(left, y), Vector2(right, y)])
	var dimensions := Vector2(img.get_size())
	return PackedVector2Array([result[0] / dimensions, result[1] / dimensions])


func _portrait_brows(portrait: TextureRect, to_stage: Transform2D) -> PackedVector2Array:
	var brows := PackedVector2Array([Vector2(0.39, 0.17), Vector2(0.61, 0.17)])
	var texture: Texture2D = portrait.texture
	if texture != null:
		var estimated_head: Vector2 = _portrait_fx_uv(texture, "head")
		var legacy_head: Vector2 = _authored_portrait_uv(texture, "head", estimated_head)
		var guessed: PackedVector2Array = _portrait_fx_anchors[texture].get("brows", brows)
		var offset: Vector2 = legacy_head - estimated_head
		brows[0] = _authored_portrait_uv(texture, "brow_left", (guessed[0] + offset).clamp(Vector2.ZERO, Vector2.ONE))
		brows[1] = _authored_portrait_uv(texture, "brow_right", (guessed[1] + offset).clamp(Vector2.ZERO, Vector2.ONE))
	var a: Vector2 = to_stage * _portrait_uv_to_global(portrait, brows[0])
	var b: Vector2 = to_stage * _portrait_uv_to_global(portrait, brows[1])
	return PackedVector2Array([a, b]) if a.x <= b.x else PackedVector2Array([b, a])


func _start_weather(pr: Dictionary, intensity: float) -> void:
	var vp: Vector2 = _vp_size()
	weather_particles.position = Vector2(vp.x * 0.5, -16.0)
	weather_particles.emission_rect_extents = Vector2(vp.x * 0.6, 8.0)
	weather_particles.amount = maxi(12, int(float(pr.get("amount", 40)) * intensity))
	weather_particles.lifetime = float(pr.get("lifetime", 4.5))
	var dir_a: Array = pr.get("direction", [0.0, 1.0])
	weather_particles.direction = Vector2(float(dir_a[0]), float(dir_a[1])) if dir_a.size() >= 2 else Vector2(0, 1)
	if absf(weather_particles.direction.y) < 0.25:
		weather_particles.position = vp * Vector2(.5, .65)
		weather_particles.emission_rect_extents.y = vp.y * .22
	elif weather_particles.direction.y < 0.0:
		weather_particles.position = Vector2(vp.x * 0.5, vp.y * 0.72)
	weather_particles.spread = float(pr.get("spread", 25.0))
	var grv_a: Array = pr.get("gravity", [0.0, 60.0])
	weather_particles.gravity = Vector2(float(grv_a[0]), float(grv_a[1])) if grv_a.size() >= 2 else Vector2(0, 60)
	var vel_a: Array = pr.get("velocity", [40.0, 90.0])
	if vel_a.size() >= 2:
		weather_particles.initial_velocity_min = float(vel_a[0])
		weather_particles.initial_velocity_max = float(vel_a[1])
	var scl_a: Array = pr.get("scale", [3.0, 5.5])
	if scl_a.size() >= 2:
		weather_particles.scale_amount_min = float(scl_a[0])
		weather_particles.scale_amount_max = float(scl_a[1])
	weather_particles.color = Color.from_string(str(pr.get("color", "#FFFFFFCC")), Color(1, 1, 1, 0.8))
	weather_particles.emitting = true


func finish_motion() -> void:
	for tween in [_item_popup_tween, _cg_layer_tween]:
		if tween != null and tween.is_running():
			tween.custom_step(1.0)
	_reposition_all_characters()
	for node in char_layer.get_children():
		if node not in slots_by_char.values():
			node.hide()
			node.queue_free()
			continue
		var pivot: Control = node.get_node("BreathPivot")
		_stop_shake(pivot)
		for key in ["vertical_action_tween", "gesture"]:
			if pivot.has_meta(key):
				var tween: Tween = pivot.get_meta(key)
				if tween.is_valid():
					tween.custom_step(1.0)
				pivot.remove_meta(key)
		pivot.get_node("GhostSprite").hide()


func _reposition_all_characters() -> void:
	for cid in slots_by_char.keys():
		_stop_move(cid)
		var node: Control = slots_by_char[cid]
		if is_instance_valid(node) and stage_state.has(cid):
			var st: Dictionary = stage_state[cid]
			_layout_slot_children(node, cid)
			_reset_look(node.get_node("BreathPivot"))
			_face(node.get_node("BreathPivot/Sprite"), st.facing == "left", false)
			node.position = _slot_target_pos(str(st.get("position", "M")), float(st.get("step_offset_x", 0.0)), st.get("placement", {}))
			node.visible = Direction.visible_actor(stage_state, cid)
			node.modulate.a = 1.0


func capture_snapshot() -> Dictionary:
	var ambient := {}
	if not _weather_id.is_empty() and _weather_remaining <= 0.:
		ambient[_weather_id] = {"intensity": _weather_strength}
	for child in _flipbook_layer.get_children():
		if child is StageFX and child.duration == 0. and not child.is_queued_for_deletion():
			ambient[child.effect] = child._params.duplicate()
	return {
		"persistent_effects": ambient,
		"bg_id": current_bg_id,
		"event_cg_active": event_cg_active,
		"item": _active_item.duplicate(),
		"think_mask": think_mask.visible,
		"stage_state": stage_state.duplicate(true),
	}


func restore_snapshot(snap: Dictionary, blocks: Array = [], before: int = 0) -> void:
	clear_stage()
	var ambient: Variant = snap.get("persistent_effects")
	if ambient is Dictionary:
		for id in ambient:
			if EffectManager.CATALOG.get(id, {}).get("kind") == "persistent" and ambient[id] is Dictionary:
				apply_visual_effect(id, "start", ambient[id], UITheme.reduce_motion)
	var bg_id: String = str(snap.get("bg_id", ""))
	var is_cg := bool(snap.get("event_cg_active", false))
	if is_cg and not Direction.has_illustration(pkg, bg_id):
		is_cg = false
		bg_id = ""
		for i in range(mini(before, blocks.size()) - 1, -1, -1):
			var block: Dictionary = blocks[i]
			if block.get("command") == "background" and not block.get("condition") and not block.get("extensions", {}).get("n2s.event_cg"):
				bg_id = str(block.asset)
				break
	if bg_id != "":
		set_background(bg_id, 0.0)
	else:
		finish_background_transition()
		current_bg_id = ""
		bg_front.texture = null
	set_event_cg_mode(is_cg, true)
	var item: Variant = snap.get("item")
	if item is Dictionary and item.get("asset") is String and Direction.has_illustration(pkg, item.asset):
		show_item_popup(item.asset, str(item.get("label", "")), str(item.get("desc", "")), true)
	think_mask.visible = bool(snap.get("think_mask", false))
	var st_map: Dictionary = snap.get("stage_state", {}) if typeof(snap.get("stage_state")) == TYPE_DICTIONARY else {}
	for cid in st_map.keys():
		var s: Dictionary = st_map[cid]
		show_or_update_character(
			str(cid), str(s.get("position", "M")), str(s.get("expression", "neutral")),
			str(s.get("variant", "default")), str(s.get("facing", "right")),
			bool(s.get("backstage", false)), "", "cut", 0.01, bool(s.get("anonymous", false)), s.get("placement")
		)
		stage_state[cid]["masked_by_show"] = bool(s.get("masked_by_show", false))
		stage_state[cid]["step_offset_x"] = float(s.get("step_offset_x", 0.0))
	_reposition_all_characters()


func show_head_bubble(cid: String, animate: bool) -> void:
	var state: Dictionary = stage_state.get(cid, {})
	if event_cg_active or not slots_by_char.has(cid) or not Direction.visible_actor(stage_state, cid):
		hide_head_bubble()
		return
	head_bubble.set_motion_allowed(animate)
	head_bubble.present(str(state.get("expression", "")), animate, _bubble_cid != cid)
	_bubble_cid = cid if head_bubble.visible else ""
	_position_head_bubble()


func hide_head_bubble() -> void:
	_bubble_cid = ""
	head_bubble.dismiss()


func set_head_bubble_visible(show_bubble: bool) -> void:
	head_bubble.visible = show_bubble and _bubble_cid != ""


func _position_head_bubble() -> void:
	if not head_bubble.visible:
		return
	var actor: Control = slots_by_char.get(_bubble_cid)
	if not is_instance_valid(actor) or not actor.visible:
		hide_head_bubble()
		return
	var portrait: TextureRect = actor.get_node("BreathPivot/Sprite")
	var to_stage: Transform2D = get_global_transform().affine_inverse()
	var brows: PackedVector2Array = _portrait_brows(portrait, to_stage)
	var faces: Array[Rect2] = []
	for other: Control in slots_by_char.values():
		if not is_instance_valid(other) or not other.visible or other.modulate.a < 0.25:
			continue
		var points: PackedVector2Array = brows if other == actor else _portrait_brows(other.get_node("BreathPivot/Sprite"), to_stage)
		var center: Vector2 = (points[0] + points[1]) * 0.5
		var width: float = maxf(points[0].distance_to(points[1]), 12.0)
		faces.append(Rect2(center - Vector2(width * 0.5, width * 0.40), Vector2(width, width * 1.10)).grow(4.0))
	var bounds := Rect2(Vector2.ZERO, _vp_size()).grow(-14.0)
	head_bubble.move_near(brows, portrait.flip_h != _portrait_native_left(portrait.texture), bounds, faces)


func set_event_cg_mode(active: bool, immediate: bool = false) -> void:
	event_cg_active = active
	if active:
		hide_head_bubble()
	if _cg_layer_tween != null and _cg_layer_tween.is_running():
		_cg_layer_tween.kill()
	var target_a: float = 0.0 if active else 1.0
	if immediate or UITheme.reduce_motion:
		char_layer.modulate.a = target_a
		return
	_cg_layer_tween = create_tween()
	_cg_layer_tween.tween_property(char_layer, "modulate:a", target_a, 0.32)


func show_item_popup(asset_id: String, label: String, desc: String = "", immediate: bool = false) -> void:
	if not is_instance_valid(item_popup_card):
		return
	if _item_popup_tween != null and _item_popup_tween.is_running():
		_item_popup_tween.kill()
	var tex: Texture2D = loader.load_texture_by_asset_id(pkg, asset_id) if (loader != null and asset_id != "") else null
	item_popup_tex.texture = tex
	item_popup_tex.visible = tex != null
	if tex != null:
		var is_px: bool = (tex.get_width() <= 160 or tex.get_height() <= 160)
		item_popup_tex.texture_filter = CanvasItem.TEXTURE_FILTER_NEAREST if is_px else CanvasItem.TEXTURE_FILTER_LINEAR
	_active_item = {"asset":asset_id, "label":label, "desc":desc}
	item_popup_title_lbl.text = label if label != "" else asset_id
	item_popup_desc_lbl.text = desc
	item_popup_desc_lbl.visible = desc != ""
	item_popup_card.reset_size()
	var cw: float = maxf(380.0, item_popup_card.get_combined_minimum_size().x)
	var vp: Vector2 = _vp_size()
	var target_y: float = vp.y * 0.16
	item_popup_card.position = Vector2((vp.x - cw) * 0.5, target_y if immediate else (target_y + 18.0))
	item_popup_card.visible = true
	if immediate or UITheme.reduce_motion:
		item_popup_card.modulate.a = 1.0
		return
	item_popup_card.modulate.a = 0.0
	_item_popup_tween = item_popup_card.create_tween().set_parallel(true)
	_item_popup_tween.tween_property(item_popup_card, "modulate:a", 1.0, 0.22)
	_item_popup_tween.tween_property(item_popup_card, "position:y", target_y, 0.24).set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)


func is_item_popup_visible() -> bool:
	return is_instance_valid(item_popup_card) and item_popup_card.visible


func dismiss_item_popup(immediate: bool = false) -> void:
	_active_item = {}
	if not is_instance_valid(item_popup_card) or not item_popup_card.visible:
		return
	if _item_popup_tween != null and _item_popup_tween.is_running():
		_item_popup_tween.kill()
	if immediate or UITheme.reduce_motion:
		item_popup_card.visible = false
		item_popup_card.modulate.a = 0.0
		return
	_item_popup_tween = item_popup_card.create_tween()
	_item_popup_tween.tween_property(item_popup_card, "modulate:a", 0.0, 0.16)
	_item_popup_tween.tween_callback(func() -> void:
		if is_instance_valid(item_popup_card):
			item_popup_card.visible = false
	)
