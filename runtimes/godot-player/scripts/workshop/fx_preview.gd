extends UIModal
## 使用独立舞台，避免其他已装包的同名预设覆盖本次预览。

const HeadBubble = preload("res://scripts/stage/head_bubble.gd")
const TYPES := {"particles": "粒子", "flipbooks": "逐帧", "masks": "转场"}

var _bubbles: Array[HeadBubble] = []
var _stage: StageCanvas
var _choices: OptionButton
var _folder: String
var _repeat: Tween


static func effect_label(effect: String) -> String:
	return "水墨晕染" if effect == "ink_wipe" else EffectManager.CATALOG.get(effect, {}).get("label", effect)


static func has_effects(row: Dictionary) -> bool:
	return row.get("playback_only", false) or (row.has("preview") and (
		not row.get("covers", []).is_empty() or not row.get("transition_masks", []).is_empty()
	))


func _init(row: Dictionary) -> void:
	super(str(row["name"]), "特效预览", "sparkles", Vector2(880, 620))
	if row.get("playback_only", false):
		card_size = Vector2(820, 420)
		var flow := HFlowContainer.new()
		flow.alignment = FlowContainer.ALIGNMENT_CENTER
		flow.add_theme_constant_override("h_separation", UITheme.space(4))
		flow.add_theme_constant_override("v_separation", UITheme.space(4))
		body.add_child(flow)
		var catalog := HeadBubble.catalog()
		for mood in catalog.icons:
			var cell := VBoxContainer.new()
			flow.add_child(cell)
			var bubble := HeadBubble.new()
			bubble.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
			cell.add_child(bubble)
			bubble.ready.connect(func() -> void: bubble.custom_minimum_size = bubble.size)
			var expressions: Array = catalog.expressions.keys().filter(func(key): return catalog.expressions[key] == mood)
			bubble.present(expressions[0], true, true)
			_bubbles.append(bubble)
			var label := UITheme.label(catalog.icons[mood].label + "\n" + " · ".join(expressions), "text_muted", "font_size_hud")
			label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
			cell.add_child(label)
		return

	_folder = row["dir"]
	_choices = OptionButton.new()
	body.add_child(_choices)
	for kind in TYPES:
		var specs: Dictionary = row["preview"][kind]
		for effect in specs:
			_choices.add_item("%s · %s" % [TYPES[kind], effect_label(effect)])
			_choices.set_item_metadata(_choices.item_count - 1, [kind, effect, specs[effect]])
	_choices.item_selected.connect(_play)
	var frame := TextureRect.new()
	frame.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	frame.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	frame.size_flags_vertical = Control.SIZE_EXPAND_FILL
	body.add_child(frame)
	var viewport := SubViewport.new()
	viewport.size = Vector2i(800, 450)
	frame.add_child(viewport)
	frame.texture = viewport.get_texture()
	_stage = StageCanvas.new()
	viewport.add_child(_stage)
	_stage.loader = self
	_stage.plugin_host = PluginHost.new()
	_stage.add_child(_stage.plugin_host)
	_stage.bg_front.stretch_mode = TextureRect.STRETCH_SCALE
	opened.connect(_play.bind(0))


func _process(delta: float) -> void:
	for bubble in _bubbles:
		bubble.advance_motion(delta)


func load_texture_by_asset_id(_pkg: Dictionary, id: String) -> Texture2D:
	if id == "light":
		return VNStyle.make_vertical_scrim(UITheme.col("text_primary"), UITheme.col("accent"))
	return VNStyle.make_vertical_scrim(UITheme.col("bg_elevated"), UITheme.col("bg_primary"))


func _play(index: int) -> void:
	if _repeat != null:
		_repeat.kill()
	_stage.clear_stage()
	_stage.set_background("dark", 0.0)
	var item: Array = _choices.get_item_metadata(index)
	var effect: String = item[1]
	var particles := _stage.weather_particles
	particles.visible = item[0] == "particles"
	set_title(title_text, "特效预览")
	if particles.visible:
		_stage.plugin_host.particle_presets[effect] = item[2]
		_stage.apply_visual_effect(effect, "start", {"intensity": 1.0})
		particles.preprocess = particles.lifetime
		if absf(particles.direction.y) < 0.1:
			particles.position.y = _stage.size.y * 0.5
			particles.emission_rect_extents.y = _stage.size.y * 0.5
		particles.restart()
		return
	var mask: bool = item[0] == "masks"
	var rel: String = item[2] if mask else item[2]["file"]
	var path := _folder.path_join(rel)
	if not PluginHost.is_safe_asset_rel(rel) or not FileAccess.file_exists(path):
		set_title(title_text, "无法读取特效贴图，请刷新内容包。")
		return
	if mask:
		_stage.plugin_host.transition_masks[effect] = path
		if _stage._load_rule_mask_tex(effect) == null:
			set_title(title_text, "无法读取转场遮罩。")
			return
		_repeat = create_tween().set_loops()
		_repeat.tween_callback(_stage.set_background.bind("light", 1.3, effect))
		_repeat.tween_interval(1.8)
		_repeat.tween_callback(_stage.set_background.bind("dark", 1.3, effect))
		_repeat.tween_interval(1.8)
	else:
		var spec: Dictionary = item[2]
		var texture := UITheme.load_external_texture(path)
		if texture == null or texture.get_width() % int(spec["frames"]) != 0:
			set_title(title_text, "无法读取逐帧贴图。")
			return
		_repeat = create_tween().set_loops()
		_repeat.tween_callback(_stage.play_flipbook_texture.bind(effect, spec, texture, {}, 1.0, false))
		_repeat.tween_interval(float(spec["frames"]) / float(spec["fps"]) + 0.65)
