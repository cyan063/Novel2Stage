extends VBoxContainer
## 素材页：立绘、背景、CG、探索地图、音乐、特效和配音。
## 子页由注册表渲染（内置与扩展同路径）；本页只做展示与事件转发，网络请求统一在 StudioView。
## 所有状态、回退提示、缺口、预估均由服务端给出；未知来源状态按字面显示，不报错。

signal subpage_changed(subpage_id: String)
signal fx_library_requested
signal fx_packs_requested
signal generate_requested(character: String, variant: String, expressions: Array, fill_gaps: bool)
signal portrait_scope_changed(character: String, variant: String)
signal outfits_requested(character: String, variant: String, anchor: String)
signal candidate_image_requested(character: String, candidate_id: String, select_after_load: bool)
signal portrait_image_requested(title: String, texture: Texture2D, background: String)
signal prompt_save_requested(character: String, key: String, prompt_text: String)
signal estimate_requested(units: int)
signal variant_candidates_debug_requested(character: String, params: Dictionary)
signal image_models_requested(on_result: Callable)
signal stature_save_requested(character: String, height_cm: int)
signal adopt_requested(character: String, variant: String, expression: String, candidate_id: String)
signal framing_requested(scope: Dictionary, texture: Texture2D)
signal candidate_delete_requested(project_id: String, character: String, variant: String, expression: String, candidate_id: String)
signal history_image_requested(character: String, variant: String, expression: String, version: String, preview_key: String)
signal portrait_facing_requested(character: String, variant: String, facing: String, portrait_sha256: String)
signal portrait_version_requested(character: String, variant: String, expression: String, version: String, image_version: String)
signal style_reference_preview_requested(choice: Dictionary, revision: int, picker: Control)
signal importance_requested(character: String, importance: String)
signal rebuild_requested
signal match_requested(scope: String)
signal open_connection_requested
signal open_library_requested
signal library_select_requested(scope: Dictionary)
signal background_editor_requested(location: String, location_name: String)
signal background_batch_requested(locations: Array)
signal exploration_map_ready(workspace: Control)
signal enable_debug_backend_requested
signal resume_preview_requested(indices: Array)
signal open_chapters_requested

const MediaPagesScript = preload("res://scripts/workshop/media_pages.gd")
const ExplorationMapWorkspace = preload("res://scripts/workshop/exploration_map_inspector.gd")
const LoadingView = preload("res://scripts/ui/ui_workshop_loading.gd")
const INSPECTOR_LAYER: int = 24

const STATE_META: Dictionary = {
	"lib": ["库命中", "success"], "gen": ["已生成", "info"], "placeholder": ["占位", "neutral"],
	"pinned": ["已锁定", "accent"], "missing": ["缺失", "warning"], "unused": ["可选", "neutral"],
}
const EXPRESSION_CN: Dictionary = {
	"neutral": "平静", "happy": "开心", "affection": "喜欢", "sad": "悲伤", "angry": "愤怒", "surprised": "惊讶",
	"serious": "严肃", "thinking": "思索", "afraid": "害怕", "awkward": "尴尬", "gloomy": "阴郁",
	"bitter": "苦涩", "doubt": "疑惑", "proud": "得意", "hurt": "受伤", "shy": "害羞",
}
const ROLE_LABELS: Dictionary = {
	"lead": ["主角", "accent"], "key": ["关键人物", "info"],
	"support": ["配角", "neutral"], "extra": ["路人", "neutral"],
}
const VIEW_MODES: Array = [
	{"id": "large", "label": "大图标"},
	{"id": "tiles", "label": "详情"},
	{"id": "list", "label": "列表"},
]
const PORTRAIT_STYLES: Dictionary = {
	"绘画": ["油画", "水彩画", "水粉画", "彩铅画"],
	"线描与素描": ["简笔画", "黑白素描", "钢笔画", "炭笔画"],
	"中国画": ["水墨画", "工笔画", "白描"],
	"动漫": ["二次元", "赛璐珞", "日式漫画", "美式漫画", "卡通"],
	"数字艺术": ["像素画", "扁平插画", "数字厚涂", "3D 渲染"],
}
const REFERENCE_REQUIRED: String = "请先为当前造型选定定妆照"
const SUBPAGES: Array = [
	{"id": "portrait", "label": "人物立绘", "icon": "user-round"},
	{"id": "background", "label": "场景背景", "icon": "image", "media": true},
	{"id": "cg", "label": "剧情 CG", "icon": "image", "media": true},
	{"id": "exploration_map", "label": "探索地图", "icon": "map"},
	{"id": "music", "label": "配乐音效", "icon": "music", "media": true},
	{"id": "fx", "label": "舞台特效", "icon": "sparkles"},
	{"id": "voice", "label": "角色配音", "icon": "mic", "media": true},
]

var nav_row: HFlowContainer
var art_plan := UIButton.new("美术制作计划", "secondary", "wallet")
var cov_lbl: Label
var body_box: VBoxContainer
var grid_box: Control
var action_lbl: Label
var estimate_lbl: Label
var gen_btn: UIButton
var rebuild_btn: UIButton
var match_btn: UIButton
var modal_layer: CanvasLayer
var inspector_modal: Control

var _subpage: String = "portrait"
var _data: Dictionary = {}
var _cur_char: String = ""
var _cur_variant: String = "default"
var _view_mode: String = "large"
var _used_only: bool = true
var _picked: Dictionary = {}
var _custom_prompts: Dictionary = {}
var _backend: String = "none"
var _candidate_tex: Dictionary = {}
# Pending deletions are false. Completed deletions also exclude stale inventory and image responses.
var _candidate_removals: Dictionary = {}
var _insp_cid: String = ""
var _insp_vid: String = "default"
var _insp_expr: String = "neutral"
var _insp_label: Label
var _insp_busy: bool = false
var _insp_locked: bool = false
var _preview_nodes: Dictionary = {}
var _status_text: String = ""
var _pack_ready: bool = true
var _has_project_libraries := true
var _preview_indices: Array = []
var _source_action: UIEmptyState
var _source_busy: bool = false
var _insp_selected_cand: String = ""
var _insp_requested_cand: String = ""
var _insp_bg_mode: String = "dark"
var _insp_show_ruler: bool = false
var _insp_ptr: TextureRect = null
var _insp_bg_rect: ColorRect = null
var _insp_ruler_box: Control = null
var _insp_film_row: HBoxContainer = null
var _insp_adopt_btn: UIButton = null
var _insp_framing_btn: UIButton = null
var _insp_facing: OptionButton
var _insp_delete_btn: UIButton = null
var _insp_gen_btn: UIButton = null
var _insp_backend_hint: Label
var _insp_count: OptionButton
var _insp_redraw_btn: UIButton
var _insp_search_btn: UIButton
var _insp_search_source: OptionButton
var _insp_search_query: LineEdit
var _insp_search_hint: Label
var _insp_source_btn: UIButton
var _insp_status_lbl: Label = null
var _insp_progress: UIProgress
var _insp_image_btn: Button
var _insp_zoom_btn: UIButton
var _candidate_job: Dictionary = {}
var _preview_tex: Dictionary = {}
var _media: Control
var _media_data: Dictionary = {}
var _map_workspace: ExplorationMapWorkspace
var _load_view: LoadingView
var _loading_sections: Dictionary = {}


func _init() -> void:
	add_theme_constant_override("separation", UITheme.space(3))
	size_flags_vertical = Control.SIZE_EXPAND_FILL
	size_flags_horizontal = Control.SIZE_EXPAND_FILL
	clip_contents = true
	add_to_group(UITheme.GROUP)
	_build()


func _build() -> void:
	var head_panel: UIPanel = UIPanel.new("card", {"pad_h": float(UITheme.space(3)), "pad_v": float(UITheme.space(2))})
	add_child(head_panel)
	nav_row = HFlowContainer.new()
	nav_row.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	nav_row.add_theme_constant_override("h_separation", UITheme.space(2))
	nav_row.add_theme_constant_override("v_separation", UITheme.space(2))
	head_panel.add_child(nav_row)
	art_plan.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	nav_row.add_child(art_plan)
	cov_lbl = UITheme.label("", "text_muted", "font_size_hud")
	cov_lbl.size_flags_horizontal = SIZE_EXPAND_FILL
	cov_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	nav_row.add_child(cov_lbl)
	_rebuild_nav_tabs()
	body_box = VBoxContainer.new()
	body_box.size_flags_vertical = Control.SIZE_EXPAND_FILL
	body_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	body_box.clip_contents = true
	body_box.add_theme_constant_override("separation", UITheme.space(3))
	add_child(body_box)
	_load_view = LoadingView.new("image", LoadingView.Layout.PORTRAITS)
	add_child(_load_view)
	modal_layer = CanvasLayer.new()
	modal_layer.layer = INSPECTOR_LAYER
	add_child(modal_layer)


func _rebuild_nav_tabs() -> void:
	if nav_row == null or not is_instance_valid(nav_row):
		return
	# 常驻控件离开场景树会错过本轮主题广播。
	for ch in nav_row.get_children():
		if ch != cov_lbl and ch != art_plan:
			nav_row.remove_child(ch)
			ch.queue_free()
	for s in SUBPAGES:
		var sid: String = str(s["id"])
		if sid == "exploration_map" and not WorkshopPages.EXPLORATION_ENABLED:
			continue
		var active: bool = sid == _subpage
		var btn: Button = Button.new()
		btn.custom_minimum_size = Vector2(UITheme.px(128), UITheme.px(44))
		var st_cfg: Dictionary = {
			"bg": UITheme.col("accent", 0.20) if active else UITheme.col("bg_primary"),
			"border": UITheme.col("accent") if active else UITheme.col("border"),
			"border_width": 1.5 if active else 1.0,
			"radius": 9.0,
			"pad_h": float(UITheme.space(3)),
			"pad_v": float(UITheme.space(2)),
		}
		for sn in ["normal", "hover", "pressed"]:
			btn.add_theme_stylebox_override(sn, UITheme.style_with("panel.plain", st_cfg))
		var row: HBoxContainer = HBoxContainer.new()
		row.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
		row.alignment = BoxContainer.ALIGNMENT_CENTER
		row.add_theme_constant_override("separation", UITheme.space(2))
		row.mouse_filter = Control.MOUSE_FILTER_IGNORE
		btn.add_child(row)
		var irec: UIIcon = UIIcon.new(
			str(s.get("icon", "package")),
			"accent" if active else "muted",
			UITheme.px(18)
		)
		row.add_child(irec)
		var lbl: Label = UITheme.label(
			str(s["label"]),
			"accent" if active else "text_primary",
			"font_size_base",
			active
		)
		lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
		row.add_child(lbl)
		btn.pressed.connect(select_subpage.bind(sid))
		nav_row.add_child(btn)
		nav_row.move_child(btn, art_plan.get_index())


func select_subpage(id: String) -> void:
	for subpage in SUBPAGES:
		if str(subpage["id"]) == id and _subpage != id:
			_subpage = id
			_rebuild_nav_tabs()
			_update_loading_view()
			_render()
			subpage_changed.emit(id)
			return


func set_media(data: Dictionary) -> void:
	_media_data = data
	if _subpage in ["background", "cg", "music", "voice"]:
		_render()


func begin_loading() -> void:
	_loading_sections = {"portrait": true, "coverage": true, "media": true}
	_update_loading_view()


func finish_loading(section: String = "") -> void:
	if section.is_empty():
		_loading_sections.clear()
	else:
		_loading_sections.erase(section)
	_update_loading_view()
	if _subpage == "exploration_map" and section in ["", "coverage"]:
		_render()


func _update_loading_view() -> void:
	var loading: bool = false
	match _subpage:
		"portrait":
			loading = _loading_sections.has("portrait") or _loading_sections.has("coverage")
		"background", "cg":
			loading = _loading_sections.has("media") or _loading_sections.has("coverage")
		"exploration_map":
			loading = _loading_sections.has("coverage")
		"music":
			loading = _loading_sections.has("media")
	_load_view.set_layout(LoadingView.Layout.PORTRAITS if _subpage == "portrait" else LoadingView.Layout.MEDIA_LIST)
	_load_view.set_message("正在加载素材…" if loading else "", loading)
	body_box.visible = not loading


func set_project(project_id: String) -> void:
	if str(_data.get("project_id", "")) == project_id:
		return
	close_inspector()
	if is_instance_valid(_map_workspace):
		body_box.remove_child(_map_workspace)
		_map_workspace.queue_free()
		_map_workspace = null
	for child in modal_layer.get_children():
		modal_layer.remove_child(child)
		child.queue_free()
	_data = {"project_id": project_id, "characters": []}
	_media_data = {}
	_media = null
	_cur_char = ""
	_cur_variant = "default"
	_backend = "none"
	_preview_tex.clear()
	_candidate_tex.clear()
	_candidate_removals.clear()
	_candidate_job.clear()
	_custom_prompts.clear()
	_picked.clear()
	_status_text = ""
	_pack_ready = true
	_has_project_libraries = true
	_preview_indices = []
	cov_lbl.text = ""
	if project_id.is_empty():
		finish_loading()
	else:
		begin_loading()
	_render()


func set_portraits(data: Dictionary) -> void:
	set_project(str(data.get("project_id", "")))
	var previous_master: Variant = _variant(_current()).get("reference_sha256")
	_data = data
	_backend = str(data.get("backend", "none"))
	var chars: Variant = data.get("characters", [])
	var list: Array = (chars as Array) if typeof(chars) == TYPE_ARRAY else []
	var ids: Array = []
	for c in list:
		if typeof(c) == TYPE_DICTIONARY:
			ids.append(str(c.get("id", "")))
	if _cur_char == "" or not ids.has(_cur_char):
		_cur_char = str(ids[0]) if not ids.is_empty() else ""
		_cur_variant = "default"
		_picked.clear()
	elif _cur_variant != "default" and _variant(_current()).is_empty():
		_cur_variant = "default"
		_picked.clear()
		_preview_tex.clear()
	if previous_master != _variant(_current()).get("reference_sha256"):
		_preview_tex.clear()
		if is_instance_valid(inspector_modal) and _insp_expr != "neutral":
			_show_inspector_image("")
	_render()
	if is_instance_valid(inspector_modal):
		_sync_candidate_actions()
		_refresh_inspector_live()
		_render_candidate_progress()


func set_coverage(assets: Dictionary) -> void:
	_has_project_libraries = assets.get("has_project_libraries", true)
	var pack_ready: bool = bool(assets.get("pack_ready", true))
	var preview_indices: Array = assets.get("preview_indices", [])
	var source_changed: bool = pack_ready != _pack_ready or preview_indices != _preview_indices
	_pack_ready = pack_ready
	_preview_indices = preview_indices
	var cov: Variant = assets.get("coverage", {})
	if typeof(cov) != TYPE_DICTIONARY:
		cov_lbl.text = ""
		return
	var parts: PackedStringArray = PackedStringArray()
	for kind in ["portrait", "background", "cg", "bgm"]:
		if (cov as Dictionary).has(kind):
			var c: Dictionary = (cov as Dictionary)[kind]
			var label: String = {"portrait": "立绘", "background": "背景", "cg": "CG", "bgm": "音乐"}[kind]
			parts.append("%s %d%%" % [label, int(round(float(c.get("ratio", 0.0)) * 100.0))])
	cov_lbl.text = "  ·  ".join(parts)
	if source_changed and _subpage in ["portrait", "background", "cg", "exploration_map"]:
		_render()


func set_source_busy(busy: bool) -> void:
	_source_busy = busy
	art_plan.disabled = busy
	if is_instance_valid(_source_action):
		_source_action._action.disabled = busy
	if is_instance_valid(match_btn):
		match_btn.disabled = busy
	if is_instance_valid(rebuild_btn):
		rebuild_btn.disabled = busy


func set_estimate(est: Dictionary) -> void:
	if estimate_lbl == null or not is_instance_valid(estimate_lbl):
		return
	if est.get("amount") == null:
		estimate_lbl.text = str(est.get("note", "生图费用未知"))
		return
	estimate_lbl.text = "预计 %.4f %s（%s）" % [
		float(est.get("amount", 0.0)), str(est.get("currency", "元")), str(est.get("note", "估算"))]


func set_status(message: String) -> void:
	_status_text = message
	if is_instance_valid(action_lbl):
		action_lbl.text = message
		action_lbl.visible = not message.is_empty()


func set_candidate_image(character: String, candidate_id: String, tex: Texture2D, select_after_load: bool = false) -> void:
	var key: String = "%s/%s" % [character, candidate_id]
	if tex == null or _candidate_removals.get(key, false):
		return
	_candidate_tex.erase(key)
	_candidate_tex[key] = tex
	if _candidate_tex.size() > 18:
		_candidate_tex.erase(_candidate_tex.keys()[0])
	if character == _insp_cid and is_instance_valid(inspector_modal):
		if select_after_load and candidate_id == _insp_requested_cand:
			_show_inspector_image(candidate_id)
		_refresh_inspector_live()


func set_preview_image(character: String, variant: String, expression: String, tex: Texture2D) -> void:
	var key: String = _preview_key(character, variant, expression)
	if tex == null:
		_preview_tex.erase(key)
	else:
		_preview_tex[key] = tex
	for node in _preview_nodes.get(key, []):
		if is_instance_valid(node):
			var preview: TextureRect = node
			preview.texture = _face_crop_texture(tex) if bool(preview.get_meta("crop", false)) else tex
	if _insp_selected_cand == "" and inspector_matches(character, variant, expression):
		_show_inspector_image("")


func _preview_key(character: String, variant: String, expression: String) -> String:
	return "%s/%s/%s" % [character, variant, expression]


func has_preview_image(character: String, variant: String, expression: String) -> bool:
	return _preview_tex.has(_preview_key(character, variant, expression))


func show_adopted_candidate(character: String, variant: String, expression: String) -> void:
	if inspector_matches(character, variant, expression):
		set_inspector_busy(false, "已选用为当前素材")
		_show_inspector_image("")
		_refresh_inspector_live()


func _bind_preview(node: TextureRect, character: String, expression: String, crop: bool = false) -> void:
	var key: String = _preview_key(character, _cur_variant, expression)
	if not _preview_nodes.has(key):
		_preview_nodes[key] = []
	_preview_nodes[key].append(node)
	node.set_meta("crop", crop)
	var tex: Texture2D = _preview_tex.get(key)
	node.texture = _face_crop_texture(tex) if crop else tex


func current_scope() -> Dictionary:
	var grid: Array = _visible_grid(_current()).duplicate()
	if not grid.any(func(cell: Dictionary) -> bool: return cell.get("expression") == "neutral"):
		for cell in _active_grid(_current()):
			if cell.get("expression") == "neutral":
				grid.push_front(cell)
				break
	return {"character": _cur_char, "variant": _cur_variant, "grid": grid}


func close_inspector() -> void:
	if is_instance_valid(inspector_modal):
		inspector_modal.hide()
		inspector_modal.queue_free()
	inspector_modal = null
	_insp_busy = false


func _current() -> Dictionary:
	var chars: Variant = _data.get("characters", [])
	if typeof(chars) == TYPE_ARRAY:
		for c in chars:
			if typeof(c) == TYPE_DICTIONARY and str(c.get("id", "")) == _cur_char:
				return c
	return {}


func _variant(c: Dictionary) -> Dictionary:
	for slot in c.get("variants", []):
		if str(slot.get("id", "")) == _cur_variant:
			return slot
	return {}


func _active_grid(c: Dictionary) -> Array:
	return _variant(c).get("full_grid", c.get("full_grid", c.get("grid", [])))


func _visible_grid(c: Dictionary) -> Array:
	var grid: Array = _active_grid(c)
	if not _used_only:
		return grid
	var visible: Array = grid.filter(func(cell: Dictionary) -> bool: return bool(cell.get("used", false)))
	return visible if not visible.is_empty() else grid


func _select_scope(character: String, variant: String) -> void:
	if _cur_char != character or _cur_variant != variant:
		_preview_tex.clear()
	_cur_char = character
	_cur_variant = variant
	_picked.clear()
	_status_text = ""
	_render()
	portrait_scope_changed.emit(character, variant)


func _render() -> void:
	_preview_nodes.clear()
	_source_action = null
	match_btn = null
	rebuild_btn = null
	for child in body_box.get_children():
		if child == _map_workspace:
			child.visible = _subpage == "exploration_map" and _pack_ready
		else:
			body_box.remove_child(child)
			child.queue_free()
	var meta: Dictionary = {}
	for s in SUBPAGES:
		if str(s["id"]) == _subpage:
			meta = s
	if not _pack_ready and _subpage in ["portrait", "background", "cg"]:
		_media = null
		if _preview_indices.is_empty():
			_source_action = UIEmptyState.new("image", "还没有素材需求", "选章生成后，这里会列出需要的立绘、背景和 CG。", "前往章节")
			_source_action.action_pressed.connect(func() -> void: open_chapters_requested.emit())
		else:
			_source_action = UIEmptyState.new("image", "已有 %d 章试玩可沿用" % _preview_indices.size(), "纳入作品后可继续制作这些章节的立绘、背景和 CG。", "沿用已有试玩")
			_source_action.action_pressed.connect(func() -> void: resume_preview_requested.emit(_preview_indices.duplicate()))
		_source_action._action.disabled = _source_busy
		_source_action.add_child(_library_button())
		body_box.add_child(_source_action)
		return
	if _subpage == "fx":
		var fx: UIEmptyState = UIEmptyState.new("sparkles", "舞台特效", "预览内置特效，或为本作品选择特效扩展。在「演出」中为片段插入特效。", "浏览特效库")
		fx.action_pressed.connect(func() -> void: fx_library_requested.emit())
		var extensions := UIButton.new("选择特效扩展", "secondary", "sparkles")
		extensions.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
		extensions.pressed.connect(fx_packs_requested.emit)
		fx.add_child(extensions)
		body_box.add_child(fx)
		return
	if _subpage == "exploration_map":
		_show_exploration_map()
		return
	body_box.add_child(_build_library_bar())
	if bool(meta.get("media", false)):
		_media = MediaPagesScript.new()
		_media.library_select_requested.connect(func(scope: Dictionary) -> void: library_select_requested.emit(scope))
		_media.background_editor_requested.connect(background_editor_requested.emit)
		_media.background_batch_requested.connect(background_batch_requested.emit)
		body_box.add_child(_media)
		_media.show_mode(_subpage, _media_data)
		return
	if (_data.get("characters", []) as Array).is_empty():
		body_box.add_child(UIEmptyState.new("users", "还没有可管理的角色", "先在“章节”页生成故事包，角色会出现在这里。"))
		return
	var scroll := ScrollContainer.new()
	scroll.size_flags_vertical = SIZE_EXPAND_FILL
	scroll.follow_focus = true
	body_box.add_child(scroll)
	var split: HBoxContainer = HBoxContainer.new()
	split.size_flags_vertical = Control.SIZE_EXPAND_FILL
	split.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	split.clip_contents = true
	split.add_theme_constant_override("separation", UITheme.space(3))
	scroll.add_child(split)
	split.add_child(_build_char_list())
	split.add_child(_build_detail())


func _show_exploration_map() -> void:
	if _loading_sections.has("coverage"):
		return
	var project_id: String = str(_data.get("project_id", ""))
	if project_id.is_empty():
		body_box.add_child(UIEmptyState.new("map", "请选择作品"))
	elif not _pack_ready:
		_source_action = UIEmptyState.new("map", "还没有可用于地图的场景", "先在章节页生成故事包。", "前往章节")
		_source_action.action_pressed.connect(open_chapters_requested.emit)
		_source_action._action.disabled = _source_busy
		body_box.add_child(_source_action)
	elif not is_instance_valid(_map_workspace):
		_map_workspace = ExplorationMapWorkspace.new(project_id)
		body_box.add_child(_map_workspace)
		exploration_map_ready.emit(_map_workspace)


func exploration_map_workspace() -> ExplorationMapWorkspace:
	return _map_workspace if _pack_ready else null


func _build_char_list() -> Control:
	var panel: UIPanel = UIPanel.new("card", {"pad_h": float(UITheme.space(3)), "pad_v": float(UITheme.space(3))})
	panel.custom_minimum_size = Vector2(UITheme.px(210), 0)
	panel.size_flags_horizontal = Control.SIZE_FILL
	panel.size_flags_vertical = Control.SIZE_EXPAND_FILL
	panel.clip_contents = true
	var col: VBoxContainer = VBoxContainer.new()
	col.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	col.size_flags_vertical = Control.SIZE_EXPAND_FILL
	col.add_theme_constant_override("separation", UITheme.space(2))
	panel.add_child(col)
	col.add_child(UITheme.label("登场角色", "text_muted", "font_size_hud"))
	var scroll: ScrollContainer = ScrollContainer.new()
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	col.add_child(scroll)
	var box: VBoxContainer = VBoxContainer.new()
	box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	box.add_theme_constant_override("separation", UITheme.space(1))
	scroll.add_child(box)
	for c in (_data.get("characters", []) as Array):
		if typeof(c) != TYPE_DICTIONARY:
			continue
		var cid: String = str(c.get("id", ""))
		var imp: String = str(c.get("importance", "support"))
		var rmeta: Array = ROLE_LABELS.get(imp, ["配角", "neutral"])
		var btn: Button = Button.new()
		btn.custom_minimum_size = Vector2(0, UITheme.px(44))
		btn.alignment = HORIZONTAL_ALIGNMENT_LEFT
		var on: bool = cid == _cur_char
		var base: Dictionary = {"bg": UITheme.col("accent", 0.14) if on else Color.TRANSPARENT,
			"border": UITheme.col("accent") if on else Color.TRANSPARENT, "border_width": 1.0 if on else 0.0,
			"radius": 7.0, "pad_h": float(UITheme.space(3)), "pad_v": 0.0}
		for sn in ["normal", "hover", "pressed"]:
			btn.add_theme_stylebox_override(sn, UITheme.style_with("panel.plain", base))
		var row: HBoxContainer = HBoxContainer.new()
		row.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
		row.offset_left = UITheme.space(3)
		row.offset_right = -UITheme.space(3)
		row.add_theme_constant_override("separation", UITheme.space(2))
		row.mouse_filter = Control.MOUSE_FILTER_IGNORE
		btn.add_child(row)
		btn.tooltip_text = str(c.get("stage_warning", ""))
		var name_lbl: Label = UITheme.label(("⚠ " if not btn.tooltip_text.is_empty() else "") + str(c.get("name", cid)), "text_primary", "font_size_base", on)
		name_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		name_lbl.clip_text = true
		name_lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
		row.add_child(name_lbl)
		var role_chip: UIChip = UIChip.new(str(rmeta[0]), str(rmeta[1]))
		role_chip.mouse_filter = Control.MOUSE_FILTER_IGNORE
		row.add_child(role_chip)
		btn.pressed.connect(func() -> void:
			_select_scope(cid, "default")
		)
		box.add_child(btn)
	return panel


func _build_detail() -> Control:
	var c: Dictionary = _current()
	var cid: String = str(c.get("id", ""))
	var imp: String = str(c.get("importance", "support"))
	var outer: UIPanel = UIPanel.new("card", {"pad_h": float(UITheme.space(3)), "pad_v": float(UITheme.space(3))})
	outer.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	outer.size_flags_vertical = Control.SIZE_EXPAND_FILL
	outer.clip_contents = true
	var col: VBoxContainer = VBoxContainer.new()
	col.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	col.size_flags_vertical = Control.SIZE_EXPAND_FILL
	col.clip_contents = true
	col.add_theme_constant_override("separation", UITheme.space(2))
	outer.add_child(col)

	var hrow: HBoxContainer = HBoxContainer.new()
	hrow.custom_minimum_size = Vector2(0, UITheme.px(32))
	hrow.add_theme_constant_override("separation", UITheme.space(2))
	col.add_child(hrow)
	hrow.add_child(UITheme.label(str(c.get("name", cid)), "text_primary", "font_size_base", true, "title"))
	var role: OptionButton = OptionButton.new()
	role.tooltip_text = "路人不参与一键制图。自动按出场场数和对白推荐，手动定位优先。"
	var role_ids: Array = ROLE_LABELS.keys()
	for id in role_ids:
		role.add_item(str(ROLE_LABELS[id][0]))
	role.select(maxi(role_ids.find(imp), 0))
	role.item_selected.connect(func(i: int) -> void: importance_requested.emit(cid, str(role_ids[i])))
	hrow.add_child(role)
	var app_str: String = str(c.get("stage_warning", ""))
	if app_str.is_empty():
		app_str = str(c.get("appearance", ""))
	var app_lbl: Label = UITheme.label(app_str, "text_muted", "font_size_hud")
	app_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	app_lbl.clip_text = true
	hrow.add_child(app_lbl)

	var inner_split: HBoxContainer = HBoxContainer.new()
	inner_split.size_flags_vertical = Control.SIZE_EXPAND_FILL
	inner_split.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	inner_split.clip_contents = true
	inner_split.add_theme_constant_override("separation", UITheme.space(3))
	col.add_child(inner_split)
	inner_split.add_child(_build_reference_column(c, cid))
	inner_split.add_child(_build_expression_explorer(c, cid))
	return outer


func _build_reference_column(c: Dictionary, cid: String) -> Control:
	var panel: UIPanel = UIPanel.new("inset", {"pad_h": float(UITheme.space(3)), "pad_v": float(UITheme.space(3))})
	panel.custom_minimum_size = Vector2(UITheme.px(266), 0)
	panel.clip_contents = true
	var col: VBoxContainer = VBoxContainer.new()
	col.add_theme_constant_override("separation", UITheme.space(2))
	panel.add_child(col)

	var manage := UIButton.new("管理造型与场景", "secondary", "image")
	manage.pressed.connect(func() -> void: outfits_requested.emit(cid, _cur_variant, ""))
	col.add_child(manage)
	var picker := OptionButton.new()
	UIInputStyle.apply(picker)
	picker.fit_to_longest_item = false
	picker.clip_text = true
	var slots: Array = c.get("variants", [])
	for i in range(slots.size()):
		var entry: Dictionary = slots[i]
		var label: String = str(entry.get("label", entry.get("id", "")))
		picker.add_item("%s · %d 场" % [label, entry.get("scene_count", 0)])
		if str(entry.get("id", "")) == _cur_variant:
			picker.select(i)
	picker.item_selected.connect(func(i: int) -> void:
		_select_scope(cid, str(slots[i]["id"]))
	)
	col.add_child(picker)

	var v: Dictionary = _variant(c)
	var cell: Dictionary = {}
	for entry in _active_grid(c):
		if str(entry.get("expression", "")) == "neutral":
			cell = entry
			break
	var header: HBoxContainer = HBoxContainer.new()
	col.add_child(header)
	var label: Label = UITheme.label("定妆照", "text_primary", "font_size_base", true)
	label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	header.add_child(label)
	var meta: Array = _cell_meta(cell)
	header.add_child(UIChip.new(str(meta[0]), str(meta[1])))

	var frame: UIPanel = UIPanel.new("card", {"pad_h": 0.0, "pad_v": 0.0})
	frame.custom_minimum_size = Vector2(0, UITheme.px(135))
	frame.size_flags_vertical = Control.SIZE_EXPAND_FILL
	frame.clip_contents = true
	col.add_child(frame)
	var tex: TextureRect = TextureRect.new()
	tex.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	tex.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	frame.add_child(tex)
	_bind_preview(tex, cid, "neutral")
	if cell.get("fallback_variant") or not bool(cell.get("has_image", false)):
		var hint := "暂用其他造型，请补定妆照" if cell.get("fallback_variant") else "还没有定妆照"
		var empty: Label = UITheme.label(hint, "text_muted", "font_size_base")
		empty.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		empty.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		empty.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
		frame.add_child(empty)

	var edit: UIButton = UIButton.new("打开定妆照", "primary", "image")
	edit.pressed.connect(func() -> void: _open_inspector(c, cid, "neutral", true, v))
	col.add_child(edit)
	var use_library: UIButton = UIButton.new("从库选用", "secondary", "folder-open")
	use_library.disabled = cell.get("state") == "pinned"
	use_library.pressed.connect(func() -> void: library_select_requested.emit({
		"kind": "portrait", "character": cid, "variant": str(v.get("id", "default")),
		"title": "%s · %s定妆照" % [c.get("name", cid), v.get("label", "")],
	}))
	col.add_child(use_library)
	return panel


func _cell_meta(cell: Dictionary) -> Array:
	if cell.get("fallback_variant"):
		return ["借用其他造型", "warning"]
	if bool(cell.get("pending", false)) and bool(cell.get("has_image", true)):
		return ["待应用", "warning"]
	if cell.get("identity_reference"):
		return ["形象重绘", "info"]
	if cell.get("source_url"):
		return ["网络图片", "info"]
	var state: String = str(cell.get("state", "unused"))
	return STATE_META.get(state, [state, "neutral"])


func _build_expression_explorer(c: Dictionary, cid: String) -> Control:
	var col: VBoxContainer = VBoxContainer.new()
	col.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	col.size_flags_vertical = Control.SIZE_EXPAND_FILL
	col.clip_contents = true
	col.add_theme_constant_override("separation", UITheme.space(2))

	col.add_child(_build_action_bar(c, cid))

	var scroll: ScrollContainer = ScrollContainer.new()
	scroll.custom_minimum_size.y = UITheme.px(100)
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	col.add_child(scroll)

	var grid: Array = _visible_grid(c)
	if _view_mode == "list":
		var vbox: VBoxContainer = VBoxContainer.new()
		vbox.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		vbox.add_theme_constant_override("separation", UITheme.space(1))
		scroll.add_child(vbox)
		grid_box = vbox
		for cell in grid:
			if typeof(cell) == TYPE_DICTIONARY:
				vbox.add_child(_make_list_row(c, cid, cell as Dictionary))
	else:
		var gbox: GridContainer = GridContainer.new()
		gbox.columns = 2 if _view_mode == "tiles" else 5
		gbox.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		gbox.add_theme_constant_override("h_separation", UITheme.space(2))
		gbox.add_theme_constant_override("v_separation", UITheme.space(2))
		scroll.add_child(gbox)
		grid_box = gbox
		for cell in grid:
			if typeof(cell) == TYPE_DICTIONARY:
				gbox.add_child(
					_make_tile_cell(c, cid, cell as Dictionary)
					if _view_mode == "tiles"
					else _make_cell(cell as Dictionary)
				)

	var note: Label = UITheme.label(
		"点击表情试生或查看。勾选多项可以批量生成。",
		"text_muted",
		"font_size_hud"
	)
	col.add_child(note)
	return col


func _build_action_bar(c: Dictionary, cid: String) -> Control:
	var panel: UIPanel = UIPanel.new("inset", {"pad_h": float(UITheme.space(3)), "pad_v": float(UITheme.space(2))})
	var col: VBoxContainer = VBoxContainer.new()
	col.add_theme_constant_override("separation", UITheme.space(1))
	panel.add_child(col)
	var row := HFlowContainer.new()
	row.custom_minimum_size = Vector2(0, UITheme.px(38))
	row.add_theme_constant_override("h_separation", UITheme.space(2))
	row.add_theme_constant_override("v_separation", UITheme.space(1))
	col.add_child(row)

	var filter := UISegmented.new([{"id": "used", "label": "剧情用到"}, {"id": "all", "label": "全部表情"}], 0)
	filter.select(0 if _used_only else 1, false)
	filter.selected.connect(func(id: String, _index: int) -> void:
		_used_only = id == "used"
		_render()
		portrait_scope_changed.emit(cid, _cur_variant)
	)
	row.add_child(filter)

	var v_seg: UISegmented = UISegmented.new(VIEW_MODES, 0)
	for i in range(VIEW_MODES.size()):
		if str(VIEW_MODES[i]["id"]) == _view_mode:
			v_seg.select(i, false)
	v_seg.selected.connect(func(vid: String, _i: int) -> void:
		_view_mode = vid
		_render()
	)
	row.add_child(v_seg)

	var actions: HBoxContainer = HBoxContainer.new()
	actions.add_theme_constant_override("separation", UITheme.space(2))
	col.add_child(actions)
	var no_backend: bool = _backend == "none"
	var slot: Dictionary = _variant(c)
	var has_reference: bool = bool(slot.get("has_reference", false))
	var gaps: Array = slot.get("gaps", [])
	var quick := OptionButton.new()
	for label in ["批量勾选", "缺失表情 (%d)" % gaps.size(), "剧情用到", "常用 8 项", "全选", "清空"]:
		quick.add_item(label)
	quick.set_item_disabled(0, true)
	quick.set_item_disabled(1, gaps.is_empty())
	quick.set_item_tooltip(1, "只勾选当前造型在剧情中用到、仍缺失或使用占位图的表情")
	quick.item_selected.connect(func(i: int) -> void:
		_quick_pick(c, ["", "gaps", "used", "common", "all", "none"][i])
	)
	UIInputStyle.apply(quick)
	actions.add_child(quick)
	gen_btn = UIButton.new("", "primary", "sparkles")
	gen_btn.pressed.connect(func() -> void: generate_requested.emit(cid, _cur_variant, _picked_list(), false))
	actions.add_child(gen_btn)
	estimate_lbl = UITheme.label("", "text_muted", "font_size_hud")
	estimate_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	estimate_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	actions.add_child(estimate_lbl)
	_sync_picked_bar()

	if no_backend:
		var warn_row := HFlowContainer.new()
		warn_row.add_theme_constant_override("h_separation", UITheme.space(2))
		col.add_child(warn_row)
		warn_row.add_child(UITheme.label("未配置生图后端", "warning", "font_size_hud"))
		var dbg_btn: UIButton = UIButton.new("启用内置调试立绘", "secondary", "wand-2")
		dbg_btn.pressed.connect(func() -> void: enable_debug_backend_requested.emit())
		warn_row.add_child(dbg_btn)
		var go: UIButton = UIButton.new("去连接中心", "ghost", "settings")
		go.pressed.connect(func() -> void: open_connection_requested.emit())
		warn_row.add_child(go)
	action_lbl = UITheme.label(_status_text, "text_muted", "font_size_hud", true)
	action_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	if _status_text.is_empty() and not has_reference:
		action_lbl.text = REFERENCE_REQUIRED
		for cell in _active_grid(c):
			if cell.get("expression") == "neutral" and cell.get("state") == "lib":
				action_lbl.text = "已匹配定妆照。生成新表情前，请先手选或采纳定妆照。"
				break
	action_lbl.visible = not action_lbl.text.is_empty()
	col.add_child(action_lbl)
	return panel


func _library_button() -> UIButton:
	var library := UIButton.new("素材库", "ghost", "library")
	library.tooltip_text = "选择本作品用于自动匹配的素材库"
	library.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
	library.pressed.connect(open_library_requested.emit)
	return library


func _build_library_bar() -> Control:
	var panel := UIPanel.new("card", {"pad_h": float(UITheme.space(3)), "pad_v": float(UITheme.space(2))})
	var row := HFlowContainer.new()
	row.alignment = FlowContainer.ALIGNMENT_END
	row.add_theme_constant_override("h_separation", UITheme.space(2))
	row.add_theme_constant_override("v_separation", UITheme.space(2))
	panel.add_child(row)
	var note := ""
	var can_match := false
	var pending := 0
	match _subpage:
		"portrait":
			note = "为全体角色匹配定妆照，同一角色的表情沿用同一套立绘。"
			for character in _data.get("characters", []):
				for variant in character.get("variants", []):
					pending += int(variant.get("pending", 0))
					can_match = can_match or variant.get("used", false)
		"background":
			note = str(_media_data.get("unit_note", "按地点匹配背景，时辰和天气由舞台呈现。"))
			can_match = not _media_data.get("backgrounds", []).is_empty()
		"music":
			note = "配乐按章轮换，音效按出现顺序轮换。手选录音会固定全篇同一标签。"
			for tracks in _media_data.get("music", {}).values():
				can_match = can_match or not tracks.is_empty()
		"cg":
			var count := 0
			for art in _media_data.get("illustrations", []):
				if art.get("kind") == "cg":
					count += 1
			note = "剧情 CG · %d 张　生成时可同时参考多位登场角色的定妆照。" % count
		"voice":
			note = "导入含 voices 文件夹的素材包，试听并把录音绑定到一句台词。配音通过当前作品的 Godot 配音 Mod 播放。"
	var hint := HBoxContainer.new()
	hint.size_flags_horizontal = SIZE_EXPAND_FILL
	hint.add_theme_constant_override("separation", UITheme.space(2))
	row.add_child(hint)
	hint.add_child(UIIcon.new("info", "muted", 18))
	var label := UITheme.label(note, "text_muted", "font_size_hud")
	label.custom_minimum_size.x = UITheme.px(260)
	label.size_flags_horizontal = SIZE_EXPAND_FILL
	label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	hint.add_child(label)
	if pending > 0 or _subpage in ["background", "cg"]:
		rebuild_btn = UIButton.new("重新应用素材 · %d" % pending if pending else "应用到故事包", "primary" if pending else "secondary", "check")
		rebuild_btn.pressed.connect(rebuild_requested.emit)
		rebuild_btn.disabled = _source_busy
		rebuild_btn.size_flags_vertical = SIZE_SHRINK_CENTER
		row.add_child(rebuild_btn)
	var controls := HBoxContainer.new()
	controls.add_theme_constant_override("separation", UITheme.space(2))
	controls.size_flags_vertical = SIZE_SHRINK_CENTER
	row.add_child(controls)
	controls.add_child(_library_button())
	if can_match and _pack_ready:
		match_btn = UIButton.new("匹配已启用的库", "secondary", "refresh-cw")
		match_btn.tooltip_text = "按已选素材库匹配本页素材。大厅中启用的扩展库需要先加入本作品。"
		match_btn.disabled = _source_busy
		match_btn.pressed.connect(_confirm_match)
		controls.add_child(match_btn)
	return panel


func _confirm_match() -> void:
	var scope := _subpage
	var subject: String = {"portrait": "全体角色的定妆照和表情", "background": "全部地点的背景", "music": "配乐、环境音和音效"}[scope]
	var notice := ""
	if not _has_project_libraries:
		notice = "本作品未加入扩展库。" + str({
			"portrait": "内置立绘仅供手选，建议先选择立绘库。",
			"background": "只能从内置背景里匹配地点。",
			"music": "只会查找可用的内置配乐和音效。"
		}[scope])
	var dialog := UIModal.new("匹配已启用的库", notice, "refresh-cw", Vector2(540, 245 if notice.is_empty() else 300), true)
	var detail := UITheme.label("从已启用的素材库重新匹配%s，直接更新故事包。\n手选、已生成和锁定的素材会保留。原先自动匹配的素材若不再命中，将改用其他可用素材或占位素材。" % subject, "text_primary")
	detail.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	dialog.body.add_child(detail)
	var cancel := dialog.add_footer_button("取消")
	cancel.pressed.connect(dialog.close)
	if not _has_project_libraries:
		var choose := dialog.add_footer_button("选择素材库", "secondary", "library")
		choose.pressed.connect(func() -> void:
			dialog.close()
			open_library_requested.emit()
		)
	var apply := dialog.add_footer_button("匹配并应用", "primary", "refresh-cw")
	apply.pressed.connect(func() -> void:
		apply.disabled = true
		dialog.close()
		match_requested.emit(scope)
	)
	dialog.restore_focus_on_close(match_btn)
	dialog.closed.connect(dialog.queue_free)
	modal_layer.add_child(dialog)
	dialog.open()
	cancel.grab_focus()


func _quick_pick(c: Dictionary, mode: String) -> void:
	_picked.clear()
	var grid: Array = _active_grid(c)
	var gaps: Array = _variant(c).get("gaps", [])
	var idx: int = 0
	for cell in grid:
		if typeof(cell) != TYPE_DICTIONARY:
			continue
		var ex: String = str(cell.get("expression", ""))
		if not _can_batch_pick(ex, str(cell.get("state", ""))):
			continue
		if mode == "gaps" and ex in gaps:
			_picked[ex] = true
		elif mode == "used" and bool(cell.get("used", false)):
			_picked[ex] = true
		elif mode == "common" and idx < 8:
			_picked[ex] = true
		elif mode == "all":
			_picked[ex] = true
		idx += 1
	_render()
	estimate_requested.emit(_picked_list().size())


func _picked_list() -> Array:
	var out: Array = []
	for k in _picked.keys():
		if bool(_picked[k]) and _can_batch_pick(str(k), ""):
			out.append(str(k))
	out.sort()
	return out


func _can_batch_pick(expression: String, state: String) -> bool:
	return state != "pinned" and (expression != "neutral" or _data.get("framing_reference", {}).is_empty())


func _face_crop_texture(ptex: Variant) -> Texture2D:
	if not (ptex is Texture2D):
		return null
	var src_tex: Texture2D = ptex as Texture2D
	if src_tex.get_width() >= 256 and src_tex.get_height() >= 256:
		var atlas: AtlasTexture = AtlasTexture.new()
		atlas.atlas = src_tex
		var tw: float = float(src_tex.get_width())
		var th: float = float(src_tex.get_height())
		atlas.region = Rect2(tw * 0.22, th * 0.03, tw * 0.56, th * 0.44)
		return atlas
	return src_tex


func _make_cell(cell: Dictionary) -> Control:
	var c: Dictionary = _current()
	var expr: String = str(cell.get("expression", ""))
	var state: String = str(cell.get("state", "missing"))
	var meta: Array = _cell_meta(cell)
	var on: bool = bool(_picked.get(expr, false))
	var locked: bool = not _can_batch_pick(expr, state)
	var border_col: Color = UITheme.col("accent") if on else UITheme.col("border")
	var base: Dictionary = {"bg": UITheme.col("accent", 0.16) if on else UITheme.col("bg_panel"),
		"border": border_col, "border_width": 1.0,
		"radius": 8.0, "pad_h": float(UITheme.space(2)), "pad_v": float(UITheme.space(2))}

	var wrap: PanelContainer = PanelContainer.new()
	wrap.custom_minimum_size = Vector2(0, UITheme.px(174))
	wrap.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	wrap.clip_contents = true
	wrap.add_theme_stylebox_override("panel", UITheme.style_with("panel.plain", base))

	var btn: Button = Button.new()
	btn.flat = true
	btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	btn.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	btn.tooltip_text = "查看%s或试生候选" % str(EXPRESSION_CN.get(expr, expr))
	btn.pressed.connect(func() -> void:
		_open_inspector(c, _cur_char, expr, expr == "neutral", _variant(c) if expr == "neutral" else cell)
	)
	wrap.add_child(btn)

	var col: VBoxContainer = VBoxContainer.new()
	col.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	col.alignment = BoxContainer.ALIGNMENT_CENTER
	col.mouse_filter = Control.MOUSE_FILTER_IGNORE
	wrap.add_child(col)

	var tr: TextureRect = TextureRect.new()
	tr.custom_minimum_size = Vector2(UITheme.px(68), UITheme.px(82))
	tr.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	tr.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	tr.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
	tr.mouse_filter = Control.MOUSE_FILTER_IGNORE
	col.add_child(tr)
	_bind_preview(tr, _cur_char, expr, true)
	var name_lbl: Label = UITheme.label(str(EXPRESSION_CN.get(expr, expr)), "text_primary", "font_size_base")
	name_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	name_lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
	col.add_child(name_lbl)
	var chip_label: String = str(meta[0])
	var chip_tone: String = str(meta[1])
	var chip: UIChip = UIChip.new(chip_label, chip_tone)
	chip.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
	chip.mouse_filter = Control.MOUSE_FILTER_IGNORE
	col.add_child(chip)
	var fb: Variant = cell.get("fallback")
	if fb != null and str(fb) != "":
		var fb_lbl: Label = UITheme.label("回退：%s" % str(EXPRESSION_CN.get(str(fb), str(fb))), "text_muted", "font_size_hud")
		fb_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		fb_lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
		col.add_child(fb_lbl)

	var top_bar: HBoxContainer = HBoxContainer.new()
	top_bar.size_flags_vertical = Control.SIZE_SHRINK_BEGIN
	top_bar.mouse_filter = Control.MOUSE_FILTER_IGNORE
	wrap.add_child(top_bar)
	var check: Button = Button.new()
	check.flat = true
	check.toggle_mode = true
	check.text = "☑" if on else "☐"
	check.add_theme_color_override("font_color", UITheme.col("text_muted"))
	check.add_theme_color_override("font_pressed_color", UITheme.col("accent"))
	check.button_pressed = on
	check.disabled = locked
	check.tooltip_text = "勾选此表情进行批量生成"
	top_bar.add_child(check)
	check.toggled.connect(func(pressed: bool) -> void:
		check.text = "☑" if pressed else "☐"
		_picked[expr] = pressed
		base["bg"] = UITheme.col("accent", 0.16) if pressed else UITheme.col("bg_panel")
		base["border"] = UITheme.col("accent") if pressed else UITheme.col("border")
		wrap.add_theme_stylebox_override("panel", UITheme.style_with("panel.plain", base))
		_sync_picked_bar()
		estimate_requested.emit(_picked_list().size())
	)
	return wrap


func _sync_picked_bar() -> void:
	var cnt: int = _picked_list().size()
	var slot := _variant(_current())
	if estimate_lbl != null and is_instance_valid(estimate_lbl):
		var missing: int = slot.get("gaps", []).size()
		estimate_lbl.text = "剧情还缺 %d 个表情" % missing if missing > 0 and cnt == 0 else ""
	if gen_btn != null and is_instance_valid(gen_btn):
		gen_btn.text = "批量生成 (%d)" % cnt
		gen_btn.disabled = _backend == "none" or cnt == 0 or not bool(slot.get("has_reference", false))


func _make_tile_cell(c: Dictionary, cid: String, cell: Dictionary) -> Control:
	var expr: String = str(cell.get("expression", ""))
	var state: String = str(cell.get("state", "missing"))
	var meta: Array = _cell_meta(cell)
	var on: bool = bool(_picked.get(expr, false))
	var panel: UIPanel = UIPanel.new("card", {"pad_h": float(UITheme.space(3)), "pad_v": float(UITheme.space(2))})
	panel.custom_minimum_size = Vector2(0, UITheme.px(88))
	panel.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	panel.clip_contents = true
	var row: HBoxContainer = HBoxContainer.new()
	row.add_theme_constant_override("separation", UITheme.space(2))
	panel.add_child(row)
	var tr: TextureRect = TextureRect.new()
	tr.custom_minimum_size = Vector2(UITheme.px(52), UITheme.px(62))
	tr.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	tr.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	row.add_child(tr)
	_bind_preview(tr, cid, expr, true)
	var info: VBoxContainer = VBoxContainer.new()
	info.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	info.add_theme_constant_override("separation", UITheme.space(1))
	row.add_child(info)
	var top_r: HBoxContainer = HBoxContainer.new()
	top_r.add_theme_constant_override("separation", UITheme.space(2))
	info.add_child(top_r)
	var chk: CheckBox = CheckBox.new()
	chk.text = "%s (%s)" % [str(EXPRESSION_CN.get(expr, expr)), expr]
	chk.button_pressed = on
	chk.disabled = not _can_batch_pick(expr, state)
	chk.toggled.connect(func(p_on: bool) -> void:
		_picked[expr] = p_on
		_sync_picked_bar()
		estimate_requested.emit(_picked_list().size())
	)
	top_r.add_child(chk)
	top_r.add_child(UIChip.new(str(meta[0]), str(meta[1])))
	var p_lbl: Label = UITheme.label(str(cell.get("prompt", "")), "text_muted", "font_size_hud")
	p_lbl.clip_text = true
	info.add_child(p_lbl)
	var tune_btn: UIButton = UIButton.new("打开", "secondary", "image")
	tune_btn.pressed.connect(func() -> void: _open_inspector(c, cid, expr, expr == "neutral", _variant(c) if expr == "neutral" else cell))
	row.add_child(tune_btn)
	panel.gui_input.connect(func(ev: InputEvent) -> void:
		if ev is InputEventMouseButton and (ev as InputEventMouseButton).double_click:
			_open_inspector(c, cid, expr, expr == "neutral", _variant(c) if expr == "neutral" else cell)
	)
	return panel


func _make_list_row(c: Dictionary, cid: String, cell: Dictionary) -> Control:
	return _make_tile_cell(c, cid, cell)


func _open_inspector(c: Dictionary, cid: String, expr: String, is_variant_base: bool, item: Dictionary) -> void:
	close_inspector()
	_insp_cid = cid
	_insp_vid = _cur_variant
	_insp_expr = expr
	_insp_selected_cand = ""
	_insp_requested_cand = ""
	_insp_locked = false
	for cell in _active_grid(c):
		if str(cell.get("expression", "")) == expr:
			_insp_locked = str(cell.get("state", "")) == "pinned"
			break
	var open_variant: String = _insp_vid
	var title_txt: String = "%s · %s · %s" % [
		str(c.get("name", cid)), str(_variant(c).get("label", open_variant)),
		"定妆照" if is_variant_base else "表情差分 / " + str(EXPRESSION_CN.get(expr, expr)),
	]

	var overlay := ColorRect.new()
	overlay.color = UITheme.col("overlay")
	overlay.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	overlay.mouse_filter = Control.MOUSE_FILTER_STOP
	modal_layer.add_child(overlay)
	inspector_modal = overlay

	var center := CenterContainer.new()
	center.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	overlay.add_child(center)
	var shell := Control.new()
	center.add_child(shell)
	overlay.resized.connect(_fit_inspector.bind(shell))
	_fit_inspector(shell)

	var card := UIPanel.new("card", {"pad_h": float(UITheme.space(4)), "pad_v": float(UITheme.space(3))})
	shell.add_child(card)
	card.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	var bounds := Control.new()
	bounds.clip_contents = true
	card.add_child(bounds)
	var col := VBoxContainer.new()
	col.add_theme_constant_override("separation", UITheme.space(2))
	bounds.add_child(col)
	col.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

	var head := HBoxContainer.new()
	head.add_theme_constant_override("separation", UITheme.space(2))
	col.add_child(head)
	var title: Label = UITheme.label(title_txt, "text_primary", "font_size_base", true, "title")
	title.clip_text = true
	title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	head.add_child(title)
	var set_jump := UIButton.new("生图设置", "ghost", "settings")
	set_jump.pressed.connect(func() -> void: open_connection_requested.emit())
	head.add_child(set_jump)
	var close_btn := UIButton.new("关闭", "ghost")
	close_btn.pressed.connect(close_inspector)
	head.add_child(close_btn)

	var body_scroll := ScrollContainer.new()
	body_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	body_scroll.follow_focus = true
	col.add_child(body_scroll)
	var body := BoxContainer.new()
	body.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	body.size_flags_vertical = Control.SIZE_EXPAND_FILL
	body.add_theme_constant_override("separation", UITheme.space(3))
	body_scroll.add_child(body)
	var left_bounds := ScrollContainer.new()
	left_bounds.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	left_bounds.follow_focus = true
	body.add_child(left_bounds)
	var left_col := VBoxContainer.new()
	left_col.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	left_col.size_flags_vertical = Control.SIZE_EXPAND_FILL
	left_col.add_theme_constant_override("separation", UITheme.space(1.5))
	left_bounds.add_child(left_col)

	var preview_bar := HBoxContainer.new()
	left_col.add_child(preview_bar)
	_insp_label = UITheme.label("", "text_muted", "font_size_hud")
	_insp_label.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_insp_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	preview_bar.add_child(_insp_label)
	_insp_source_btn = UIButton.new("复制来源", "ghost")
	_insp_source_btn.pressed.connect(func() -> void:
		DisplayServer.clipboard_set(_insp_source_btn.tooltip_text)
		_insp_source_btn.text = "已复制"
	)
	preview_bar.add_child(_insp_source_btn)
	_insp_zoom_btn = UIButton.new("查看大图", "ghost", "image")
	_insp_zoom_btn.pressed.connect(_open_inspector_image.bind(title_txt))
	preview_bar.add_child(_insp_zoom_btn)

	_insp_image_btn = Button.new()
	_insp_image_btn.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_insp_image_btn.custom_minimum_size.y = UITheme.px(100)
	_insp_image_btn.clip_contents = true
	_insp_image_btn.tooltip_text = "点击查看大图"
	_insp_image_btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	_insp_image_btn.pressed.connect(_open_inspector_image.bind(title_txt))
	left_col.add_child(_insp_image_btn)
	_insp_bg_rect = ColorRect.new()
	_insp_bg_rect.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_insp_image_btn.add_child(_insp_bg_rect)
	_insp_bg_rect.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

	_insp_ptr = TextureRect.new()
	_insp_ptr.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	_insp_ptr.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	_insp_ptr.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_insp_image_btn.add_child(_insp_ptr)
	_insp_ptr.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_insp_ruler_box = Control.new()
	_insp_ruler_box.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_insp_ruler_box.visible = _insp_show_ruler
	_insp_image_btn.add_child(_insp_ruler_box)
	_insp_ruler_box.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	var dlg_mask := ColorRect.new()
	dlg_mask.anchor_top = 0.75
	dlg_mask.anchor_right = 1.0
	dlg_mask.anchor_bottom = 1.0
	dlg_mask.color = UITheme.col("overlay", 0.52)
	dlg_mask.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_insp_ruler_box.add_child(dlg_mask)
	var dlg_lbl: Label = UITheme.label("对话框遮挡区", "text_muted", "font_size_hud")
	dlg_lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
	dlg_lbl.anchor_left = 0.04
	dlg_lbl.anchor_top = 0.77
	_insp_ruler_box.add_child(dlg_lbl)
	_refresh_inspector_backdrop()

	var film_scroll := ScrollContainer.new()
	film_scroll.custom_minimum_size.y = UITheme.px(76)
	film_scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	film_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_RESERVE
	left_col.add_child(film_scroll)
	_insp_film_row = HBoxContainer.new()
	_insp_film_row.add_theme_constant_override("separation", UITheme.space(1))
	film_scroll.add_child(_insp_film_row)

	var candidate_actions := HFlowContainer.new()
	candidate_actions.add_theme_constant_override("h_separation", UITheme.space(2))
	candidate_actions.add_theme_constant_override("v_separation", UITheme.space(2))
	left_col.add_child(candidate_actions)
	_insp_adopt_btn = UIButton.new("使用此候选", "primary", "check")
	_insp_adopt_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_insp_adopt_btn.disabled = true
	_insp_adopt_btn.pressed.connect(func() -> void:
		if not _insp_busy and _insp_selected_cand != "":
			if _insp_selected_cand.begins_with("history:"):
				_change_portrait_version(_insp_selected_cand.get_slice("/", 2))
				return
			if is_variant_base and not _data.get("framing_reference", {}).is_empty():
				_open_framing()
				return
			set_inspector_busy(true, "正在保存选中的候选…")
			adopt_requested.emit(cid, open_variant, expr, _insp_selected_cand)
	)
	candidate_actions.add_child(_insp_adopt_btn)
	_insp_delete_btn = UIButton.new("删除候选", "secondary", "trash-2")
	_insp_delete_btn.disabled = true
	_insp_delete_btn.pressed.connect(func() -> void:
		if _insp_selected_cand.is_empty():
			_confirm_current_deletion()
		else:
			_confirm_candidate_deletion()
	)
	candidate_actions.add_child(_insp_delete_btn)
	_insp_framing_btn = UIButton.new("构图校准", "secondary", "image")
	_insp_framing_btn.visible = is_variant_base
	_insp_framing_btn.pressed.connect(_open_framing)
	candidate_actions.add_child(_insp_framing_btn)
	_insp_facing = OptionButton.new()
	_insp_facing.add_item("原图朝右")
	_insp_facing.add_item("原图朝左")
	_insp_facing.tooltip_text = "按原图中人物面向的画面方向标注。应用素材后，舞台自动镜像当前造型和关联表情。"
	UIInputStyle.apply(_insp_facing)
	_insp_facing.item_selected.connect(func(index: int) -> void:
		if _insp_busy or _insp_locked or not _insp_selected_cand.is_empty():
			return
		var digest: String = str(_variant(_current()).get("reference_sha256", ""))
		set_inspector_busy(true, "正在保存原图朝向…")
		portrait_facing_requested.emit(cid, open_variant, "left" if index == 1 else "right", digest)
	)
	candidate_actions.add_child(_insp_facing)

	var right_bounds := ScrollContainer.new()
	right_bounds.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	right_bounds.follow_focus = true
	body.add_child(right_bounds)
	var right := VBoxContainer.new()
	right.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	right.size_flags_vertical = Control.SIZE_EXPAND_FILL
	right.add_theme_constant_override("separation", UITheme.space(2))
	right_bounds.add_child(right)

	var tabs := UISegmented.new([
		{"id": "search", "label": "联网搜索", "icon": "search"},
		{"id": "generate", "label": "API 生成", "icon": "sparkles"},
	])
	for button in tabs.get_children():
		button.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	right.add_child(tabs)
	var search_form := _build_portrait_search(cid, str(c.get("name", cid)).strip_edges(), open_variant, expr)
	right.add_child(search_form)

	var scroller := ScrollContainer.new()
	scroller.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroller.custom_minimum_size.y = UITheme.px(80)
	scroller.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_RESERVE
	scroller.follow_focus = true
	right.add_child(scroller)
	body_scroll.resized.connect(func() -> void:
		var stacked: bool = body_scroll.size.x < UITheme.px(620)
		body.vertical = stacked
		_insp_image_btn.custom_minimum_size.y = UITheme.px(170 if stacked else 100)
		left_bounds.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED if stacked else ScrollContainer.SCROLL_MODE_AUTO
		right_bounds.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED if stacked else ScrollContainer.SCROLL_MODE_AUTO
		scroller.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED if stacked else ScrollContainer.SCROLL_MODE_RESERVE
	)
	var form := VBoxContainer.new()
	form.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	form.add_theme_constant_override("separation", UITheme.space(2))
	scroller.add_child(form)

	_insp_backend_hint = UITheme.label("请先在「生图设置」中配置生图后端", "text_muted", "font_size_hud")
	_insp_backend_hint.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	form.add_child(_insp_backend_hint)
	var h_spin: SpinBox
	var style_opt: OptionButton
	var style_edit: LineEdit
	var reference_picker: VBoxContainer
	var local_mode: UISegmented
	if is_variant_base:
		h_spin = SpinBox.new()
		h_spin.min_value = 100
		h_spin.max_value = 230
		h_spin.step = 1
		h_spin.value = int(c.get("height_cm", 172))
		h_spin.suffix = " cm"

	var count_row := HBoxContainer.new()
	count_row.add_theme_constant_override("separation", UITheme.space(2))
	form.add_child(count_row)
	count_row.add_child(UITheme.label("每轮生成", "text_muted", "font_size_hud"))
	_insp_count = OptionButton.new()
	for count in [1, 2, 4]:
		_insp_count.add_item("", count)
	_insp_count.tooltip_text = "按连接中心的生图单价估算，切换模型后请核对单价。"
	count_row.add_child(_insp_count)
	if is_variant_base:
		style_opt = OptionButton.new()
		style_opt.add_item("不附加画风")
		style_opt.add_item("自定义")
		for category in PORTRAIT_STYLES:
			style_opt.add_separator(category)
			for style in PORTRAIT_STYLES[category]:
				style_opt.add_item(style)
		form.add_child(UIField.new("附加画风", style_opt))
		style_edit = UIField.line("输入自定义画风")
		UIInputStyle.apply(style_edit)
		style_edit.hide()
		form.add_child(style_edit)
		style_opt.item_selected.connect(func(index: int) -> void: style_edit.visible = index == 1)
		var picker_script = preload("res://scripts/workshop/image_reference_picker.gd")
		var auto_label := "自动参考"
		if _data.get("style_reference", {}):
			auto_label = "作品画风 · " + str(_data.style_reference.label)
		if open_variant != "default":
			auto_label = "沿用默认造型的人物形象" if c.get("has_reference") else "暂无默认定妆照，按提示词生成"
		reference_picker = picker_script.new(_data.get("style_references", []), auto_label)
		reference_picker.preview_requested.connect(style_reference_preview_requested.emit.bind(reference_picker))
		form.add_child(reference_picker)
		local_mode = UISegmented.new(["参考画风", "保留人物形象"])
		local_mode.hide()
		form.add_child(local_mode)
		reference_picker.automatic_changed.connect(func(_automatic: bool) -> void:
			local_mode.visible = reference_picker.selection().get("kind") == "file"
			local_mode.select(0, true)
		)
		local_mode.selected.connect(func(_id: String, index: int) -> void:
			_insp_gen_btn.text = "重绘候选" if index == 1 else "生成候选"
		)
	else:
		form.add_child(UITheme.label("沿用当前造型的定妆照，仅重绘面部", "text_muted", "font_size_hud"))

	var pkey: String = "variant:%s" % open_variant if is_variant_base else (expr if open_variant == "default" else "%s:%s" % [open_variant, expr])
	form.add_child(UITheme.label("人物描述" if is_variant_base else "表情描述", "text_primary", "font_size_base", true))
	var p_edit := TextEdit.new()
	p_edit.text = str(_custom_prompts.get("%s/%s" % [cid, pkey], item.get("prompt", "")))
	p_edit.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	p_edit.custom_minimum_size.y = UITheme.px(182)
	UIInputStyle.apply(p_edit)
	form.add_child(p_edit)

	var options := VBoxContainer.new()
	options.add_theme_constant_override("separation", UITheme.space(2))
	options.hide()
	var options_button := UIButton.new("高级设置", "ghost", "sliders-horizontal")
	options_button.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
	options_button.pressed.connect(func() -> void:
		options.visible = not options.visible
		options_button.text = "收起高级设置" if options.visible else "高级设置"
	)
	form.add_child(options_button)
	form.add_child(options)

	var model_row := HBoxContainer.new()
	model_row.add_theme_constant_override("separation", UITheme.space(2))
	model_row.add_child(UITheme.label("模型", "text_muted", "font_size_hud"))
	var mdl_opt := OptionButton.new()
	mdl_opt.fit_to_longest_item = false
	mdl_opt.clip_text = true
	mdl_opt.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	mdl_opt.add_item("跟随全局设置")
	mdl_opt.set_item_metadata(0, "")
	mdl_opt.set_item_tooltip(0, str(_data.get("active_model", "")))
	model_row.add_child(mdl_opt)
	var detect := UIButton.new("检测模型", "secondary", "refresh-cw")
	detect.visible = bool(_data.get("can_list_image_models", false))
	model_row.add_child(detect)
	detect.pressed.connect(func() -> void:
		detect.disabled = true
		detect.text = "检测中…"
		image_models_requested.emit(func(result: Dictionary) -> void:
			if not is_instance_valid(mdl_opt):
				return
			var selected: String = mdl_opt.get_selected_metadata()
			mdl_opt.item_count = 1
			mdl_opt.select(0)
			for model in result.get("models", []):
				if not is_variant_base and not model.get("supports_reference", false):
					continue
				var id: String = model["id"]
				mdl_opt.add_item(id)
				mdl_opt.set_item_metadata(mdl_opt.item_count - 1, id)
				if id == selected:
					mdl_opt.select(mdl_opt.item_count - 1)
			detect.disabled = false
			detect.text = "重新检测"
			detect.tooltip_text = str(result.get("error", ""))
			if mdl_opt.item_count == 1:
				detect.text = "未检出，重试"
		)
	)
	if is_variant_base:
		model_row.add_child(UITheme.label("身高", "text_muted", "font_size_hud"))
		model_row.add_child(h_spin)
	options.add_child(model_row)

	var bg_row := HBoxContainer.new()
	bg_row.add_theme_constant_override("separation", UITheme.space(2))
	bg_row.add_child(UITheme.label("预览背景", "text_muted", "font_size_hud"))
	var modes: Array[String] = ["dark", "light", "panel"]
	var backgrounds := UISegmented.new([
		{"id": "dark", "label": "深色"},
		{"id": "light", "label": "浅色"},
		{"id": "panel", "label": "中性"},
	], maxi(modes.find(_insp_bg_mode), 0))
	backgrounds.selected.connect(func(id: String, _index: int) -> void:
		_insp_bg_mode = id
		_refresh_inspector_backdrop()
	)
	bg_row.add_child(backgrounds)
	options.add_child(bg_row)

	var ruler_row := HBoxContainer.new()
	ruler_row.add_theme_constant_override("separation", UITheme.space(2))
	ruler_row.add_child(UITheme.label("显示对话框遮挡线", "text_muted", "font_size_hud"))
	var ruler := UIToggle.new(_insp_show_ruler)
	ruler.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	ruler.toggled.connect(func(on: bool) -> void:
		_insp_show_ruler = on
		_insp_ruler_box.visible = on
	)
	ruler_row.add_child(ruler)
	options.add_child(ruler_row)

	_insp_status_lbl = UITheme.label("", "text_muted", "font_size_hud")
	_insp_status_lbl.clip_text = true
	_insp_status_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	right.add_child(_insp_status_lbl)
	_insp_progress = UIProgress.new()
	_insp_progress.custom_minimum_size.y = UITheme.px(6)
	_insp_progress.modulate.a = 0.0
	right.add_child(_insp_progress)

	var actions := HFlowContainer.new()
	actions.alignment = FlowContainer.ALIGNMENT_END
	actions.add_theme_constant_override("h_separation", UITheme.space(2))
	actions.add_theme_constant_override("v_separation", UITheme.space(2))
	right.add_child(actions)
	var save_btn := UIButton.new("保存设置", "ghost")
	save_btn.pressed.connect(func() -> void:
		_custom_prompts["%s/%s" % [cid, pkey]] = p_edit.text.strip_edges()
		prompt_save_requested.emit(cid, pkey, p_edit.text.strip_edges())
		if is_variant_base:
			stature_save_requested.emit(cid, int(h_spin.value))
	)
	actions.add_child(save_btn)

	_insp_redraw_btn = UIButton.new("以此图重绘", "secondary", "sparkles")
	_insp_redraw_btn.tooltip_text = "保留五官、发型和服饰，按当前画风生成新的定妆照候选"
	actions.add_child(_insp_redraw_btn)
	_insp_gen_btn = UIButton.new("生成候选", "primary", "sparkles")
	var submit := func(use_web: bool) -> void:
		var params: Dictionary = {
			"variant": open_variant, "expression": expr, "prompt": p_edit.text.strip_edges(),
			"count": _insp_count.get_selected_id(), "model_override": str(mdl_opt.get_selected_metadata()),
		}
		if is_variant_base:
			params["height_cm"] = int(h_spin.value)
			if style_opt.selected == 1:
				params["style_override"] = style_edit.text.strip_edges()
			elif style_opt.selected > 1:
				params["style_override"] = style_opt.get_item_text(style_opt.selected)
			var choice: Dictionary = reference_picker.selection()
			if use_web or (choice.get("kind") == "file" and local_mode.current_index == 1):
				var image: Texture2D = _insp_ptr.texture if use_web else reference_picker._local_thumbnail
				if use_web:
					choice = {"kind": "web", "id": _insp_selected_cand}
				params["reference"] = choice.merged({"purpose": "identity", "confirmed": true})
				var message := "将此图和人物描述、当前画风及故事梗概发给生图后端（%s），按当前设置生成 %d 张候选，可能产生费用。原图保持不变，请确认已获授权。" % [_backend, params.count]
				_open_image_confirmation(
					"按此人物形象重绘？", message,
					func() -> void: variant_candidates_debug_requested.emit(cid, params),
					image, _insp_redraw_btn if use_web else _insp_gen_btn
				)
				return
			params["reference"] = choice
		variant_candidates_debug_requested.emit(cid, params)
	_insp_gen_btn.pressed.connect(submit.bind(false))
	_insp_redraw_btn.pressed.connect(submit.bind(true))
	actions.add_child(_insp_gen_btn)
	tabs.selected.connect(func(id: String, _index: int) -> void:
		search_form.visible = id == "search"
		scroller.visible = id == "generate"
		actions.visible = scroller.visible
		set_jump.visible = scroller.visible
	)
	var prefer_search: bool = _backend == "none" and not _data.get("local_only", false) and not _data.get("demo_mode", false)
	tabs.select(0 if prefer_search else 1, true)
	set_inspector_busy(false, "已锁定素材" if _insp_locked else "")
	_show_inspector_image("")
	_refresh_inspector_live()
	_render_candidate_progress()

	var recent: Array = _inspector_candidates()
	for candidate in recent.slice(0, 6):
		var candidate_id: String = str(candidate.get("id", ""))
		if not _candidate_tex.has("%s/%s" % [cid, candidate_id]):
			candidate_image_requested.emit(cid, candidate_id, false)


func _fit_inspector(shell: Control) -> void:
	var available: Vector2 = get_viewport().get_visible_rect().size - Vector2.ONE * UITheme.px(48)
	shell.custom_minimum_size = available.min(Vector2(UITheme.px(1400), UITheme.px(880))).max(Vector2.ONE)


func _build_portrait_search(cid: String, person: String, variant: String, expr: String) -> VBoxContainer:
	var form := VBoxContainer.new()
	form.size_flags_vertical = Control.SIZE_EXPAND_FILL
	form.add_theme_constant_override("separation", UITheme.space(3))
	_insp_search_source = OptionButton.new()
	_insp_search_source.add_item("360 图片")
	_insp_search_source.add_item("Bangumi")
	form.add_child(UIField.new("搜索来源", _insp_search_source))
	var book := str(_data.get("title", "")).strip_edges().left(60)
	var keywords := person if book == person else (book + " " + person).strip_edges()
	var suffix := " 立绘" if expr == "neutral" else " %s 立绘" % EXPRESSION_CN.get(expr, expr)
	keywords = keywords.left(100 - suffix.length()).strip_edges() + suffix
	_insp_search_query = UIField.line("输入搜图关键词", keywords)
	_insp_search_query.max_length = 100
	form.add_child(UIField.new("搜索关键词", _insp_search_query))
	_insp_search_source.item_selected.connect(func(index: int) -> void:
		var previous := keywords if index == 1 else person.left(100)
		if _insp_search_query.text == previous:
			_insp_search_query.text = person.left(100) if index == 1 else keywords
		_insp_search_query.placeholder_text = "输入角色名" if index == 1 else "输入搜图关键词"
		_render_candidate_progress()
	)
	_insp_search_query.text_changed.connect(func(_text: String) -> void: _render_candidate_progress())
	_insp_search_hint = UITheme.label("", "text_muted", "font_size_hud")
	_insp_search_hint.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	form.add_child(_insp_search_hint)
	_insp_search_btn = UIButton.new("联网搜图", "primary", "search")
	_insp_search_btn.pressed.connect(func() -> void:
		variant_candidates_debug_requested.emit(cid, {
			"source": "bangumi" if _insp_search_source.selected == 1 else "360",
			"variant": variant, "expression": expr, "query": _insp_search_query.text.strip_edges(), "confirmed": true,
		})
	)
	form.add_child(_insp_search_btn)
	var tip := UITheme.label(
		"选中网络候选后，可在「API 生成」中按此图重绘。" if expr == "neutral"
		else "仅在本地将搜到的面部合成到定妆照。请检查人物和表情是否匹配。",
		"text_muted", "font_size_hud"
	)
	tip.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	form.add_child(tip)
	return form


func _open_inspector_image(title: String) -> void:
	if is_instance_valid(_insp_ptr) and _insp_ptr.texture != null:
		portrait_image_requested.emit(title, _insp_ptr.texture, _insp_bg_mode)


func _refresh_inspector_backdrop() -> void:
	if _insp_bg_rect == null or not is_instance_valid(_insp_bg_rect):
		return
	_insp_bg_rect.color = UITheme.preview_backdrop(_insp_bg_mode)


func inspector_matches(character: String, variant: String, expression: String) -> bool:
	return is_instance_valid(inspector_modal) and _insp_cid == character and _insp_vid == variant and _insp_expr == expression


func set_inspector_busy(busy: bool, message: String) -> void:
	if not is_instance_valid(inspector_modal):
		return
	_insp_busy = busy
	_insp_status_lbl.text = message
	_sync_candidate_actions()
	_render_candidate_progress()


func _sync_candidate_actions() -> void:
	var current: bool = _insp_selected_cand.is_empty()
	var historical: bool = _insp_selected_cand.begins_with("history:")
	var cell: Dictionary = _inspector_cell()
	var selected_key: String = "%s/%s" % [_insp_cid, _insp_selected_cand]
	var unavailable: bool = _insp_busy or _insp_selected_cand.is_empty() or _candidate_removals.has(selected_key)
	_insp_adopt_btn.disabled = unavailable or _insp_locked
	_insp_adopt_btn.text = (
		"恢复此版本" if historical
		else "校准并选用" if _insp_expr == "neutral" and not _data.get("framing_reference", {}).is_empty()
		else "使用此候选"
	)
	_insp_delete_btn.text = "删除当前素材" if current else "删除候选"
	_insp_delete_btn.visible = not historical
	_insp_delete_btn.disabled = (
		_insp_busy or _insp_locked or not bool(cell.get("has_local", false)) if current else unavailable
	)
	var has_reference: bool = not _data.get("framing_reference", {}).is_empty()
	var active := _variant(_current())
	var has_master: bool = bool(active.get("has_reference", false))
	_insp_facing.visible = current and _insp_expr == "neutral" and has_master and bool(cell.get("has_local", false))
	_insp_facing.disabled = _insp_busy or _insp_locked
	_insp_facing.select(1 if active.get("portrait_facing") == "left" else 0)
	var can_frame: bool = has_reference if not _insp_selected_cand.is_empty() else has_master
	_insp_framing_btn.disabled = (
		_insp_busy or historical or not can_frame or not is_instance_valid(_insp_ptr) or _insp_ptr.texture == null
	)
	_insp_framing_btn.tooltip_text = "" if can_frame else "请先选用一张定妆照作为项目构图参考"


func _open_framing() -> void:
	if _insp_expr != "neutral" or not is_instance_valid(_insp_ptr) or _insp_ptr.texture == null:
		return
	var reference: Dictionary = _data.get("framing_reference", {}).duplicate()
	for character in _data.get("characters", []):
		if character.get("id") == reference.get("character"):
			reference["name"] = character.get("name", reference["character"])
			break
	var marks: Dictionary = {}
	var slot: Dictionary = _variant(_current())
	var current: bool = _insp_selected_cand.is_empty()
	if current:
		for cell in slot.get("grid", []):
			if cell.get("expression") == "neutral" and cell.get("framing") is Dictionary:
				marks = cell["framing"].get("marks", {})
				break
	framing_requested.emit({
		"character": _insp_cid,
		"variant": _insp_vid,
		"candidate_id": _insp_selected_cand,
		"reference": reference,
		"marks": marks,
		"can_adopt": not reference.is_empty() and not _insp_locked and (
			bool(slot.get("has_reference", false)) if current else not _insp_adopt_btn.disabled
		),
		"can_set_reference": current and not _insp_locked and bool(slot.get("has_reference", false)),
		"portrait_sha256": slot.get("reference_sha256", ""),
	}, _insp_ptr.texture)


func _inspector_cell() -> Dictionary:
	for cell in _variant(_current()).get("full_grid", []):
		if cell.get("expression") == _insp_expr:
			return cell
	return {}


func _change_portrait_version(version: String) -> void:
	var expected: String = str(_inspector_cell().get("image_version", "")) if version.is_empty() else ""
	set_inspector_busy(true, "正在更新立绘素材…")
	portrait_version_requested.emit(_insp_cid, _insp_vid, _insp_expr, version, expected)


func _confirm_current_deletion() -> void:
	_open_image_confirmation(
		"删除当前素材？",
		"图片会移入历史版本，可随时恢复。点击「应用素材」后更新故事包。",
		_change_portrait_version.bind("")
	)


func _confirm_candidate_deletion() -> void:
	var project_id: String = str(_data.get("project_id", ""))
	var character: String = _insp_cid
	var variant: String = _insp_vid
	var expression: String = _insp_expr
	var candidate_id: String = _insp_selected_cand
	var key: String = "%s/%s" % [character, candidate_id]
	var remove := func() -> void:
		if _candidate_removals.has(key):
			return
		_candidate_removals[key] = false
		_sync_candidate_actions()
		candidate_delete_requested.emit(project_id, character, variant, expression, candidate_id)
	_open_image_confirmation(
		"删除这张候选图？", "已选用的素材仍会保留。", remove, _insp_ptr.texture
	)


func _open_image_confirmation(title: String, message: String, on_confirm: Callable, texture: Texture2D = null, redraw_button: UIButton = null) -> void:
	var height: float = 270.0 if texture == null else 470.0
	var icon := "sparkles" if redraw_button else "trash-2"
	var confirm := UIModal.new(title, "", icon, Vector2(540, height), true)
	var detail: Label = UITheme.label(message, "text_muted", "font_size_hud")
	detail.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	confirm.body.add_child(detail)
	if texture != null:
		var preview_bg := ColorRect.new()
		preview_bg.color = _insp_bg_rect.color
		preview_bg.clip_contents = true
		preview_bg.size_flags_vertical = Control.SIZE_EXPAND_FILL
		confirm.body.add_child(preview_bg)
		var preview := TextureRect.new()
		preview.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		preview.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
		preview.texture = texture
		preview_bg.add_child(preview)
		preview.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

	var cancel: UIButton = confirm.add_footer_button("取消")
	var action: UIButton = confirm.add_footer_button("确认重绘" if redraw_button else "删除", "primary" if redraw_button else "danger", icon)
	cancel.pressed.connect(confirm.close)
	action.pressed.connect(func() -> void:
		action.disabled = true
		confirm.close()
		on_confirm.call()
	)
	confirm.closed.connect(confirm.queue_free)
	confirm.restore_focus_on_close(redraw_button if redraw_button else _insp_delete_btn)
	inspector_modal.add_child(confirm)
	confirm.open()
	cancel.grab_focus()


func finish_candidate_deletion(project_id: String, character: String, variant: String, expression: String, candidate_id: String, error: String) -> void:
	if _data.get("project_id", "") != project_id:
		return
	var key: String = "%s/%s" % [character, candidate_id]
	if error.is_empty():
		_candidate_removals[key] = true
		_candidate_tex.erase(key)
		for item in _data.get("characters", []):
			if str(item.get("id", "")) == character:
				item["candidates"] = item.get("candidates", []).filter(
					func(entry: Dictionary) -> bool: return str(entry.get("id", "")) != candidate_id
				)
				break
	else:
		_candidate_removals.erase(key)
	var message: String = "已删除候选图" if error.is_empty() else error
	set_status(message)
	if not inspector_matches(character, variant, expression):
		return
	if _insp_selected_cand == candidate_id and error.is_empty():
		var pending_selection: String = _insp_requested_cand
		_show_inspector_image("")
		_insp_requested_cand = pending_selection if pending_selection != candidate_id else ""
	_sync_candidate_actions()
	_refresh_inspector_live()
	if not _insp_busy:
		_insp_status_lbl.text = message
		_insp_status_lbl.tooltip_text = message
		_render_candidate_progress()


func update_candidate_progress(project_id: String, character: String, variant: String, expr: String, progress: float, message: String, indeterminate: bool = true) -> void:
	if _data.get("project_id", "") != project_id:
		return
	_candidate_job = {
		"project_id": project_id, "character": character, "variant": variant, "expression": expr,
		"progress": progress, "message": message, "indeterminate": indeterminate,
	}
	_render_candidate_progress()


func clear_candidate_progress(message: String) -> void:
	var matching: bool = _inspector_has_candidate_job()
	_candidate_job.clear()
	if is_instance_valid(inspector_modal) and not _insp_busy:
		if matching:
			_insp_status_lbl.text = message
			_insp_status_lbl.tooltip_text = message
		elif _insp_status_lbl.text == "另有候选正在生成":
			_insp_status_lbl.text = ""
	_render_candidate_progress()


func _inspector_has_candidate_job() -> bool:
	return (
		not _candidate_job.is_empty()
		and _candidate_job.get("project_id") == _data.get("project_id")
		and inspector_matches(_candidate_job["character"], _candidate_job["variant"], _candidate_job["expression"])
	)


func _render_candidate_progress() -> void:
	if not is_instance_valid(inspector_modal) or not is_instance_valid(_insp_gen_btn):
		return
	var pending: bool = not _candidate_job.is_empty()
	var needs_master: bool = _insp_expr != "neutral" and not bool(_variant(_current()).get("has_reference", false))
	var unavailable := _insp_busy or _insp_locked or pending or needs_master
	var blocked := ""
	if _data.get("local_only", false):
		blocked = "作品仅限本地，无法联网搜图"
	elif _data.get("demo_mode", false):
		blocked = "演示模式下无法联网搜图"
	var service := _insp_search_source.get_item_text(_insp_search_source.selected)
	_insp_search_hint.text = "只向 %s 发送上方关键词。选用前请核实图片授权。" % service if blocked.is_empty() else blocked
	_insp_search_source.disabled = pending or _insp_busy
	_insp_search_btn.disabled = unavailable or not blocked.is_empty() or _insp_search_query.text.strip_edges().is_empty()
	_insp_backend_hint.visible = _backend == "none"
	_insp_gen_btn.disabled = unavailable or _backend == "none"
	_insp_redraw_btn.disabled = _insp_gen_btn.disabled
	_insp_gen_btn.tooltip_text = REFERENCE_REQUIRED if needs_master else ""
	var matching: bool = _inspector_has_candidate_job()
	_insp_progress.modulate.a = 1.0 if matching else 0.0
	_insp_progress.indeterminate = matching and bool(_candidate_job.get("indeterminate", true))
	if matching:
		_insp_progress.value = float(_candidate_job["progress"])
		if not _insp_busy:
			_insp_status_lbl.text = str(_candidate_job["message"])
			_insp_status_lbl.tooltip_text = _insp_status_lbl.text
	elif pending and _insp_status_lbl.text.is_empty():
		_insp_status_lbl.text = "另有候选正在生成"
	elif needs_master and _insp_status_lbl.text.is_empty():
		_insp_status_lbl.text = REFERENCE_REQUIRED
	elif not needs_master and _insp_status_lbl.text == REFERENCE_REQUIRED:
		_insp_status_lbl.text = ""


func _inspector_candidates() -> Array:
	var items: Array = []
	var last_batch := ""
	var batch_size := 0
	for character in _data.get("characters", []):
		if str(character.get("id", "")) != _insp_cid:
			continue
		for candidate in character.get("candidates", []):
			var key: String = "%s/%s" % [_insp_cid, str(candidate.get("id", ""))]
			if _candidate_removals.get(key, false):
				continue
			if str(candidate.get("variant", "default")) == _insp_vid and str(candidate.get("expression", "neutral")) == _insp_expr:
				var reference: Variant = candidate.get("reference_sha256")
				if _insp_expr != "neutral" and (not reference or reference != _variant(character).get("reference_sha256")):
					continue
				# Newest batches first, with search results in ranked order.
				var batch := str(candidate.get("id", "")).get_slice("_", 0)
				if batch != last_batch or not batch.begins_with("web-"):
					batch_size = 0
				items.insert(batch_size, candidate)
				batch_size += 1
				last_batch = batch
		break
	return items


func update_candidate_metadata(character: String, candidates: Array) -> void:
	for item in _data.get("characters", []):
		if str(item.get("id", "")) == character:
			var entries: Array = item.get("candidates", [])
			var known: Dictionary = {}
			for entry in entries:
				known[entry.get("id")] = true
			for candidate in candidates:
				if not known.has(candidate.get("id")):
					entries.append(candidate)
			item["candidates"] = entries
			break
	_refresh_inspector_live()


func _show_inspector_image(candidate_id: String) -> void:
	if not is_instance_valid(inspector_modal) or not is_instance_valid(_insp_ptr):
		return
	var tex: Texture2D
	if candidate_id.is_empty():
		tex = _preview_tex.get(_preview_key(_insp_cid, _insp_vid, _insp_expr))
	else:
		tex = _candidate_tex.get("%s/%s" % [_insp_cid, candidate_id])
		if tex == null:
			return
	_insp_ptr.texture = tex
	_insp_image_btn.disabled = tex == null
	_insp_zoom_btn.disabled = tex == null
	_insp_requested_cand = ""
	_insp_selected_cand = candidate_id
	var source: Dictionary = {}
	if candidate_id.is_empty():
		_insp_label.text = "还没有素材" if tex == null else "当前素材"
		source = _inspector_cell()
	elif candidate_id.begins_with("history:"):
		_insp_label.text = "历史版本"
	else:
		_insp_label.text = "候选预览"
		for item in _inspector_candidates():
			if item.get("id") == candidate_id:
				source = item
				break
	_insp_source_btn.text = "复制来源"
	_insp_source_btn.tooltip_text = str(source.get("source_url", ""))
	_insp_source_btn.visible = not _insp_source_btn.tooltip_text.is_empty()
	_insp_label.tooltip_text = str(source.get("source_title", ""))
	_insp_redraw_btn.visible = _insp_expr == "neutral" and candidate_id.begins_with("web-") and _insp_source_btn.visible
	if source.has("identity_reference"):
		_insp_label.text += " · 形象重绘，授权待核实"
	elif _insp_source_btn.visible:
		_insp_label.text += " · 网络图片，授权待核实"
	if source.get("matting_pending", false):
		_insp_label.text += " · 选用时在本机重试抠图"
	_sync_candidate_actions()


func _refresh_inspector_live() -> void:
	if not is_instance_valid(inspector_modal) or not is_instance_valid(_insp_film_row):
		return
	var price: Variant = _data.get("image_unit_price")
	for index in _insp_count.item_count:
		var count := _insp_count.get_item_id(index)
		var cost := "费用未知" if price == null else "预计 ¥%.4f" % (price * count)
		_insp_count.set_item_text(index, "%d 张 · %s" % [count, cost])
	for ch in _insp_film_row.get_children():
		_insp_film_row.remove_child(ch)
		ch.queue_free()
	var current := UIButton.new("当前", "secondary" if _insp_selected_cand.is_empty() else "ghost")
	current.pressed.connect(func() -> void:
		_show_inspector_image("")
		_refresh_inspector_live()
	)
	_insp_film_row.add_child(current)
	var history: Array = _inspector_cell().get("history", [])
	for index: int in range(history.size()):
		var version: String = history[index]
		var key: String = "history:%s/%s/%s" % [_insp_vid, _insp_expr, version]
		var button := UIButton.new("历史版本 %d" % (history.size() - index), "secondary" if key == _insp_selected_cand else "ghost")
		button.pressed.connect(func() -> void:
			if _candidate_tex.has("%s/%s" % [_insp_cid, key]):
				_show_inspector_image(key)
				_refresh_inspector_live()
			else:
				_insp_requested_cand = key
				history_image_requested.emit(_insp_cid, _insp_vid, _insp_expr, version, key)
		)
		_insp_film_row.add_child(button)
	var items: Array = _inspector_candidates()
	if items.is_empty():
		return
	for i in range(items.size()):
		var cid: String = _insp_cid
		var candidate_id: String = str(items[i].get("id", ""))
		var tex: Texture2D = _candidate_tex.get("%s/%s" % [cid, candidate_id])
		var btn: Button = Button.new()
		btn.custom_minimum_size = Vector2(UITheme.px(49), UITheme.px(52))
		btn.toggle_mode = true
		var selected: bool = candidate_id == _insp_selected_cand
		btn.button_pressed = selected
		if selected:
			btn.add_theme_stylebox_override("pressed", UITheme.style_with("panel.plain", {
				"bg": UITheme.col("accent", 0.16), "border": UITheme.col("accent"),
				"border_width": 1.0, "radius": 6.0
			}))
		btn.tooltip_text = "候选 %d  ·  %s" % [items.size() - i, str(items[i].get("model", ""))]
		if items[i].has("source_url"):
			btn.tooltip_text += "\n" + str(items[i].get("source_title", ""))
		if tex != null:
			btn.icon = tex
			btn.expand_icon = true
		else:
			btn.text = str(items.size() - i)
		btn.pressed.connect(func() -> void:
			if tex == null:
				_insp_requested_cand = candidate_id
				candidate_image_requested.emit(cid, candidate_id, true)
			else:
				_show_inspector_image(candidate_id)
				_refresh_inspector_live()
		)
		_insp_film_row.add_child(btn)


func notify_candidates_finished(character: String, variant: String, expression: String, message: String, candidate_id: String = "") -> void:
	if not inspector_matches(character, variant, expression):
		return
	set_inspector_busy(false, message)
	if not candidate_id.is_empty() and _inspector_candidates().any(func(c: Dictionary) -> bool: return c.get("id") == candidate_id):
		_show_inspector_image(candidate_id)
	_refresh_inspector_live()


func refresh_theme() -> void:
	_rebuild_nav_tabs()
	_render()
	_refresh_inspector_backdrop()


func open_inspector_for_expression(expr: String = "angry") -> void:
	var c: Dictionary = _current()
	var cid: String = str(c.get("id", ""))
	if cid == "":
		return
	var target_cell: Dictionary = {"expression": expr, "prompt": ""}
	for cell in _active_grid(c):
		if typeof(cell) == TYPE_DICTIONARY and str(cell.get("expression", "")) == expr:
			target_cell = cell as Dictionary
			break
	_open_inspector(c, cid, expr, expr == "neutral", _variant(c) if expr == "neutral" else target_cell)
