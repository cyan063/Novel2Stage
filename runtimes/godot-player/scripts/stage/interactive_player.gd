class_name InteractivePlayer
extends Control
## 商业级视觉小说交互播放器主控（全屏沉浸舞台、标题主界面、幕间过场、2.5D 镜头联动与图文多槽存档）。

signal exit_to_studio_requested()
signal quit_requested()
signal playback_completed()

const ThemeRegistryScript = preload("res://scripts/core/theme_registry.gd")
const PackageLoaderScript = preload("res://scripts/package_loader.gd")
const AudioDirectorScript = preload("res://scripts/audio_director.gd")
const EffectManagerScript = preload("res://scripts/effect_manager.gd")
const SaveSystemScript = preload("res://scripts/save_system.gd")
const StageCanvasScript = preload("res://scripts/stage/stage_canvas.gd")
const Lighting = preload("res://scripts/stage/scene_lighting.gd")
const BacklogView = preload("res://scripts/stage/backlog_view.gd")
const Conditions = preload("res://scripts/core/story_conditions.gd")
const Direction = preload("res://scripts/stage/scene_direction.gd")
const ReadingTracks = preload("res://scripts/core/reading_tracks.gd")
const VNStyleScript = preload("res://scripts/stage/vn_style.gd")
const TitleOverlayScript = preload("res://scripts/stage/title_overlay.gd")
const SaveGalleryModalScript = preload("res://scripts/stage/save_gallery_modal.gd")
const VNSettingsModalScript = preload("res://scripts/stage/vn_settings_modal.gd")
const DiscoveryTrackerScript = preload("res://scripts/stage/discovery_tracker.gd")
const FlowchartModalScript = preload("res://scripts/stage/flowchart_modal.gd")
const CharacterCodexModalScript = preload("res://scripts/stage/character_codex_modal.gd")
const ModManagerModalScript = preload("res://scripts/stage/mod_manager_modal.gd")
const UIDialogueScript = preload("res://scripts/ui/ui_dialogue.gd")
const UIHudDockScript = preload("res://scripts/ui/ui_hud_dock.gd")
const UIChoicePanelScript = preload("res://scripts/ui/ui_choice_panel.gd")
const UIChapterCardScript = preload("res://scripts/ui/ui_chapter_card.gd")
const UILocationCardScript = preload("res://scripts/ui/ui_location_card.gd")
const UICenterNarrationScript = preload("res://scripts/ui/ui_center_narration.gd")
const UIStatusBadgeScript = preload("res://scripts/ui/ui_status_badge.gd")

const WEATHER_LABELS: Dictionary = {
	"clear": "晴", "overcast": "阴", "rain": "雨", "heavy_rain": "暴雨",
	"snow": "雪", "fog": "雾", "storm": "雷暴", "unknown": ""
}

var plugin_host: Node = null
var loader: Node
var audio: Node
var _pending_choice: Dictionary = {}
var _active_theme_spec: Dictionary = {}
var effects: Node
var stage_canvas: Control

var aspect_container: AspectRatioContainer
var stage_viewport: Panel
var location_card: PanelContainer
var status_badge: UIStatusBadge
var float_layer: Control

var hud_root: Control
var dialogue_ui: UIDialogue
var body_rtl: RichTextLabel
var hud_dock: UIHudDock
var choice_panel: Control
var chapter_card: Control
var plugin_overlay_root: Control
var _plugin_modals: Array[Control] = []

var director_bar: HBoxContainer
var director_drawer: HBoxContainer
var scene_select: OptionButton
var back_studio_btn: Button
var host_return_label: String = "返回工坊"
var _current_page_keys: PackedStringArray = []
var _current_page_blocks: Array[Dictionary] = []
var _sentence_continues := false
var _finishing_sentence := false

var center_narration: UICenterNarration
var center_overlay: Label
var plain_body_text: String = ""
var choice_overlay: Control
var choice_vbox: VBoxContainer

var eyecatch_overlay: Control

var backlog_overlay: UIModal
var backlog_scroll: ScrollContainer
var backlog_list_vbox: VBoxContainer

var discovery: RefCounted
var title_overlay: Control
var save_gallery_modal: UIModal
var flowchart_modal: UIModal
var codex_modal: UIModal
var mod_manager_modal: UIModal
var settings_modal: UIModal
var confirm_modal: UIModal
var _confirm_desc_lbl: Label
var _confirm_ok_btn: UIButton
var _confirm_action: Callable = Callable()
var _current_pack_path: String = ""
var quick_fix: Callable
var _fix_button: Button
var _fix_dialog: UIModal

var pkg: Dictionary = {}
var variables: Dictionary = {}
var curr_scene_id: String = ""
var _sorted_scene_ids: Array[String] = []
var _chapter_titles: Dictionary = {}
var _chapter_heading_keys: Dictionary = {}
var _scene_intro: Dictionary = {}
var exec_queue: Array = []
var queue_idx: int = 0
var history_stack: Array[Dictionary] = []
var backlog_entries: Array[Dictionary] = []
var _backlog_offset: int = 0

var _from_studio: bool = false
var _skip_eyecatch: bool = false
var _ui_hidden: bool = false
var auto_mode: bool = false
var skip_mode: bool = false
var _typing_tween: Tween = null
var _performance := Direction.new()
var _performance_focus := ""
var _typing_center := false
var _text_prefix_chars := 0
var _auto_remaining: float = 0.0
var _fps_before_stage: int = -1
var _waiting_advance: bool = false
var _reaction_shot: bool = false
var _brief_remaining := -1.0
var _routes: Dictionary = {}
var _route_duration := 0.0
var _stage_pause_remaining: float = 0.0:
	set(value):
		# 普通走位由画布 Tween 驱动，跳过等待也要先落到终点。
		if _stage_pause_remaining > 0.0 and value <= 0.0 and _route_duration == 0.0:
			stage_canvas.finish_motion()
		_stage_pause_remaining = value
		for cid in _routes.keys():
			var route: Dictionary = _routes[cid]
			var elapsed := _route_duration - value
			var settled := value <= 0.0 or elapsed >= float(route.duration)
			stage_canvas.draw_entrance(cid, route.motion, elapsed * 1000.0, settled, route.departing, route.get("spacing", 0.0))
			if settled:
				_routes.erase(cid)
		if value <= 0.0:
			_route_duration = 0.0
		if value <= 0.0 and _reaction_shot:
			_reaction_shot = false
			dialogue_ui.show()
var _cursor_clock: float = 0.0
var _skip_accum: float = 0.0
var _cached_stage_thumb: Image = null


func _init() -> void:
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	loader = PackageLoaderScript.new()
	add_child(loader)
	audio = AudioDirectorScript.new()
	add_child(audio)
	effects = EffectManagerScript.new()
	add_child(effects)
	discovery = DiscoveryTrackerScript.new()
	_build_ui()
	_apply_prefs(settings_modal.prefs, "init")


func _exit_tree() -> void:
	_restore_stage_fps_limit()


func _build_ui() -> void:
	var win_bg: ColorRect = ColorRect.new()
	win_bg.color = Color("#070A0F")
	win_bg.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	add_child(win_bg)

	aspect_container = AspectRatioContainer.new()
	aspect_container.ratio = 16.0 / 9.0
	aspect_container.stretch_mode = AspectRatioContainer.STRETCH_FIT
	aspect_container.resized.connect(func() -> void: _apply_stage_aspect(settings_modal.prefs))
	aspect_container.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	add_child(aspect_container)

	stage_viewport = Panel.new()
	stage_viewport.clip_contents = true
	stage_viewport.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	stage_viewport.size_flags_vertical = Control.SIZE_EXPAND_FILL
	stage_viewport.add_theme_stylebox_override("panel", StyleBoxEmpty.new())
	stage_viewport.gui_input.connect(_on_stage_gui_input)
	aspect_container.add_child(stage_viewport)

	stage_canvas = StageCanvasScript.new()
	stage_viewport.add_child(stage_canvas)

	var click_catcher: Control = Control.new()
	click_catcher.z_index = 5
	click_catcher.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	click_catcher.mouse_filter = Control.MOUSE_FILTER_PASS
	stage_viewport.add_child(click_catcher)

	_build_location_and_hud()
	_build_overlays_and_modals()


func _build_location_and_hud() -> void:
	location_card = UILocationCardScript.new()
	location_card.position = Vector2(28, 22)
	stage_viewport.add_child(location_card)

	# 《活侠传》式右上角常驻心相与羁绊状态挂件
	status_badge = UIStatusBadgeScript.new()
	status_badge.anchor_left = 1.0
	status_badge.anchor_right = 1.0
	status_badge.offset_left = -520
	status_badge.offset_right = -26
	status_badge.offset_top = 22
	status_badge.offset_bottom = 58
	stage_viewport.add_child(status_badge)

	float_layer = Control.new()
	float_layer.z_index = 13
	float_layer.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	float_layer.mouse_filter = Control.MOUSE_FILTER_IGNORE
	stage_viewport.add_child(float_layer)

	hud_root = Control.new()
	hud_root.z_index = 14
	hud_root.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	hud_root.mouse_filter = Control.MOUSE_FILTER_IGNORE
	stage_viewport.add_child(hud_root)

	dialogue_ui = UIDialogueScript.new()
	hud_root.add_child(dialogue_ui)
	body_rtl = dialogue_ui.body

	hud_dock = UIHudDockScript.new()
	dialogue_ui.hud_slot.add_child(hud_dock)
	hud_dock.set_items([
		{"id": "auto", "label": "自动", "icon": "play", "tip": "自动播放 (A)"},
		{"id": "skip", "label": "快进", "icon": "fast-forward", "tip": "快进 (Ctrl)"},
		{"id": "compare", "label": "原著", "icon": "book-open", "tip": "临时对照原著与舞台，再按返回 (Shift+V) · V 切换阅读模式"},
		{"id": "backlog", "label": "回看", "icon": "history", "tip": "剧情回看与单句回溯 (B)"},
		{"id": "save", "label": "存档", "icon": "save", "tip": "保存存档 (F5 快存)"},
		{"id": "load", "label": "读档", "icon": "folder-open", "tip": "读取存档 (F9 快读)"},
		{"id": "settings", "label": "设置", "icon": "settings", "tip": "环境与演出设定"},
		{"id": "title", "label": "标题", "icon": "home", "tip": "返回作品标题 / 退出 (Esc)"},
	])
	hud_dock.pressed.connect(_on_hud_pressed)
	_fix_button = hud_dock.add_extra("quick_fix", "快修此句 (E)", "pencil")
	_fix_button.visible = false


func _on_hud_pressed(item_id: String) -> void:
	match item_id:
		"quick_fix":
			_edit_line()
		"back":
			step_backward()
		"auto":
			_toggle_auto()
		"skip":
			_toggle_skip()
		"compare":
			_toggle_reading_track(true)
		"backlog":
			_toggle_backlog()
		"fate":
			_open_flowchart()
		"codex":
			_open_codex()
		"save":
			_open_save_gallery()
		"load":
			_open_load_gallery()
		"hide":
			_toggle_hide_ui()
		"settings":
			_open_settings()
		"title":
			_request_return_title()


func _make_hud_btn(txt: String, cb: Callable) -> Button:
	var b: UIButton = UIButton.new(txt, "ghost")
	b.font_key = "font_size_hud"
	b.pressed.connect(cb)
	return b


func _build_overlays_and_modals() -> void:
	center_narration = UICenterNarrationScript.new()
	center_overlay = center_narration.label
	hud_root.add_child(center_narration)

	choice_panel = UIChoicePanelScript.new()
	choice_panel.z_index = 15
	choice_panel.chosen.connect(_on_choice_index)
	choice_overlay = choice_panel
	stage_viewport.add_child(choice_panel)

	# 工坊试玩专属折叠式导演浮层（独立发布时完全隐藏）
	director_bar = HBoxContainer.new()
	director_bar.visible = false
	director_bar.z_index = 18
	director_bar.anchor_left = 1.0; director_bar.anchor_right = 1.0
	director_bar.offset_left = -520; director_bar.offset_right = -20
	director_bar.offset_top = 16; director_bar.offset_bottom = 48
	director_bar.alignment = BoxContainer.ALIGNMENT_END
	director_bar.add_theme_constant_override("separation", 8)
	director_bar.mouse_filter = Control.MOUSE_FILTER_IGNORE
	director_drawer = HBoxContainer.new()
	director_drawer.visible = false
	scene_select = OptionButton.new()
	scene_select.custom_minimum_size = Vector2(220, 0)
	scene_select.item_selected.connect(func(idx: int) -> void:
		if idx >= 0 and idx < _sorted_scene_ids.size() and _sorted_scene_ids[idx] != curr_scene_id:
			_load_scene(_sorted_scene_ids[idx], 0, true)
	)
	director_drawer.add_child(scene_select)
	director_bar.add_child(director_drawer)
	var fate_top_btn: Button = _make_hud_btn("命运", _open_flowchart)
	fate_top_btn.tooltip_text = "命运轨迹流程图 (F)"
	director_bar.add_child(fate_top_btn)
	var codex_top_btn: Button = _make_hud_btn("人物", _open_codex)
	codex_top_btn.tooltip_text = "登场人物志 (C)"
	director_bar.add_child(codex_top_btn)
	back_studio_btn = _make_hud_btn("⬅ 返回工坊", _on_exit_pressed)
	director_bar.add_child(back_studio_btn)
	stage_viewport.add_child(director_bar)

	# 章节幕间过场卡（Chapter Eyecatch）
	chapter_card = UIChapterCardScript.new()
	chapter_card.z_index = 22
	eyecatch_overlay = chapter_card
	chapter_card.finished.connect(func() -> void:
		# The opening block is already selected for saves but has not been presented.
		queue_idx -= 1
		_pump_until_pause()
	)
	stage_viewport.add_child(chapter_card)

	# 时间轴对话历史（从上往下按阅读顺序排列）
	var backlog_modal: UIModal = UIModal.new("剧情回看", "按阅读顺序显示对白与旁白", "history", Vector2(1440, 860))
	backlog_modal.z_index = 25
	backlog_overlay = backlog_modal
	var bl_scroll: ScrollContainer = ScrollContainer.new()
	bl_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	bl_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	backlog_scroll = bl_scroll
	backlog_modal.body.add_child(bl_scroll)
	backlog_list_vbox = VBoxContainer.new()
	backlog_list_vbox.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	backlog_list_vbox.add_theme_constant_override("separation", UITheme.space(2))
	bl_scroll.add_child(backlog_list_vbox)
	add_child(backlog_modal)

	title_overlay = TitleOverlayScript.new()
	title_overlay.visible = false
	title_overlay.z_index = 32
	title_overlay.start_new_requested.connect(_start_fresh_from_title)
	title_overlay.continue_latest_requested.connect(func(sid: String) -> void:
		title_overlay.visible = false
		load_from_slot(sid)
	)
	title_overlay.open_load_gallery_requested.connect(func() -> void:
		save_gallery_modal.open_gallery(_pkg_id(), "load", false)
	)
	title_overlay.open_flowchart_requested.connect(_open_flowchart)
	title_overlay.open_codex_requested.connect(_open_codex)
	title_overlay.open_mod_manager_requested.connect(_open_mod_manager)
	title_overlay.open_settings_requested.connect(_open_settings)
	title_overlay.return_studio_requested.connect(_on_exit_pressed)
	title_overlay.quit_game_requested.connect(quit_requested.emit)
	stage_viewport.add_child(title_overlay)

	save_gallery_modal = SaveGalleryModalScript.new()
	save_gallery_modal.z_index = 36
	save_gallery_modal.bind_audio(audio)
	save_gallery_modal.slot_save_requested.connect(func(sid: String) -> void:
		save_to_slot(sid, _cached_stage_thumb)
		save_gallery_modal.refresh_cards()
	)
	save_gallery_modal.slot_load_requested.connect(func(sid: String) -> void:
		save_gallery_modal.close()
		title_overlay.visible = false
		load_from_slot(sid)
	)
	stage_viewport.add_child(save_gallery_modal)

	flowchart_modal = FlowchartModalScript.new()
	flowchart_modal.z_index = 37
	flowchart_modal.bind_audio(audio)
	flowchart_modal.scene_jump_requested.connect(func(sid: String) -> void:
		title_overlay.visible = false
		_load_scene(sid, 0, true)
	)
	flowchart_modal.checkpoint_jump_requested.connect(func(cp_k: String) -> void:
		title_overlay.visible = false
		_jump_to_checkpoint(cp_k)
	)
	stage_viewport.add_child(flowchart_modal)

	codex_modal = CharacterCodexModalScript.new()
	codex_modal.z_index = 38
	codex_modal.bind_audio(audio)
	stage_viewport.add_child(codex_modal)

	mod_manager_modal = ModManagerModalScript.new()
	mod_manager_modal.z_index = 41
	mod_manager_modal.bind_audio(audio)
	mod_manager_modal.theme_switch_requested.connect(func(spec: Dictionary) -> void: apply_stage_theme(spec))
	mod_manager_modal.reload_mods_requested.connect(_reload_package_with_mods)
	stage_viewport.add_child(mod_manager_modal)

	plugin_overlay_root = Control.new()
	plugin_overlay_root.z_index = 39
	plugin_overlay_root.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	plugin_overlay_root.mouse_filter = Control.MOUSE_FILTER_IGNORE
	stage_viewport.add_child(plugin_overlay_root)

	settings_modal = VNSettingsModalScript.new()
	settings_modal.z_index = 40
	settings_modal.bind_audio(audio)
	settings_modal.prefs_changed.connect(_apply_prefs)
	settings_modal.return_title_requested.connect(_request_return_title)
	settings_modal.return_host_requested.connect(_request_return_host)
	add_child(settings_modal)

	confirm_modal = UIModal.new("返回确认", "", "alert-triangle", Vector2(540, 260))
	confirm_modal.z_index = 46
	_confirm_desc_lbl = UITheme.label("", "text_primary", "font_size_base")
	_confirm_desc_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	confirm_modal.body.add_child(_confirm_desc_lbl)
	confirm_modal.footer.visible = true
	var cancel_btn: UIButton = UIButton.new("继续阅读", "ghost")
	cancel_btn.pressed.connect(func() -> void: confirm_modal.close())
	confirm_modal.footer.add_child(cancel_btn)
	_confirm_ok_btn = UIButton.new("确认返回", "primary", "arrow-left")
	_confirm_ok_btn.pressed.connect(func() -> void:
		confirm_modal.close()
		if _confirm_action.is_valid():
			_confirm_action.call()
	)
	confirm_modal.footer.add_child(_confirm_ok_btn)
	add_child(confirm_modal)


func _process(delta: float) -> void:
	if not is_visible_in_tree():
		return
	stage_canvas.head_bubble.set_motion_allowed(_head_bubble_motion_allowed())
	if chapter_card.visible:
		if _is_skipping() and not _any_modal_open():
			chapter_card.dismiss(true)
		return
	if _stage_pause_remaining > 0.0:
		if not _any_modal_open():
			_stage_pause_remaining = 0.0 if _is_skipping() else maxf(0.0, _stage_pause_remaining - delta)
			if _stage_pause_remaining == 0.0:
				_pump_until_pause()
		return
	_cursor_clock += delta
	if not _waiting_advance or choice_overlay.visible:
		return
	if not _any_modal_open() and not _is_skipping():
		if not _performance.running.is_empty():
			_performance.tick(delta * 1000.0, _apply_performance_step)
		if _brief_remaining >= 0.0:
			_brief_remaining = maxf(0.0, _brief_remaining - delta)
			if _brief_remaining == 0.0:
				step_forward()
			return
		if _sentence_ready():
			_pump_until_pause()
			return
	if _is_skipping() and not _any_modal_open():
		_skip_accum += delta
		if _skip_accum >= 0.085:
			_skip_accum = 0.0
			_finish_typing()
			if _is_skipping():
				step_forward()
	elif auto_mode and _typing_tween == null and _performance.running.is_empty() and not _any_modal_open():
		_auto_remaining = maxf(0.0, _auto_remaining - delta)
		if _auto_remaining == 0.0:
			step_forward()


func _any_plugin_modal_open() -> bool:
	for pm in _plugin_modals:
		if is_instance_valid(pm) and pm.visible:
			return true
	return false


func _any_modal_open() -> bool:
	if is_instance_valid(_fix_dialog) and _fix_dialog.visible:
		return true
	return title_overlay.visible or save_gallery_modal.visible or flowchart_modal.visible or codex_modal.visible or mod_manager_modal.visible or settings_modal.visible or backlog_overlay.visible or (confirm_modal != null and confirm_modal.visible) or _any_plugin_modal_open()


func _pkg_id() -> String:
	return str(pkg.get("manifest", {}).get("package_id", "default"))


func _apply_stage_aspect(p: Dictionary) -> void:
	if aspect_container == null:
		return
	var mode_str: String = str(p.get("stage_aspect", "fill"))
	aspect_container.stretch_mode = AspectRatioContainer.STRETCH_FIT
	if mode_str == "16_9":
		aspect_container.ratio = 16.0 / 9.0
	else:
		var sz: Vector2 = aspect_container.size
		if sz.x > 16.0 and sz.y > 16.0:
			aspect_container.ratio = sz.x / sz.y
		else:
			aspect_container.ratio = 16.0 / 9.0
	if stage_canvas != null:
		stage_canvas.constrain_slots_to_16_9 = true
		stage_canvas._on_resized()


func _apply_reading_metrics_only(p: Dictionary) -> void:
	var r_scale: float = clampf(float(p.get("ui_scale", 1.0)), 0.80, 1.40)
	var l_sep: int = int(p.get("line_spacing", 6))
	var family: String = str(p.get("dialogue_font_family", ""))
	var color: String = str(p.get("dialogue_font_color", ""))
	if dialogue_ui != null and dialogue_ui.has_method("apply_reading_metrics"):
		dialogue_ui.apply_reading_metrics(r_scale, l_sep)
		dialogue_ui.set_reading_font(family, color)
	else:
		body_rtl.add_theme_constant_override("line_separation", l_sep)
	if center_narration != null and center_narration.has_method("apply_reading_scale"):
		center_narration.apply_reading_scale(r_scale)
		center_narration.set_reading_font(family, color)


func _display_block_text(blk: Dictionary, p: Dictionary = {}) -> String:
	var eff_prefs: Dictionary = settings_modal.prefs if p.is_empty() else p
	return ReadingTracks.text(blk, eff_prefs.reading_track)


func _silent_page(block: Dictionary) -> bool:
	_brief_remaining = -1.0
	if not plain_body_text.is_empty() or block.get("type") != "narration":
		return false
	_brief_remaining = clampf(float(ReadingTracks.brief(block).get("hold_ms", 0)) / 1000.0, 0.0, 2.5)
	dialogue_ui.hide()
	center_narration.hide_now()
	return true


func _refresh_current_dialogue_text(p: Dictionary) -> void:
	if not _waiting_advance or queue_idx < 1 or queue_idx > exec_queue.size():
		return
	_finish_typing()
	_performance.settle(_apply_performance_step)
	var current: Variant = exec_queue[queue_idx - 1]
	if typeof(current) != TYPE_DICTIONARY or _opt_str(current, "type") not in ["dialogue", "narration", "thought"]:
		return
	if not _current_page_blocks.is_empty():
		var rebuilt := ""
		for line in _current_page_blocks:
			rebuilt += _display_block_text(line, p)
		plain_body_text = rebuilt
	if not _current_page_blocks.is_empty() and _silent_page(_current_page_blocks[0]):
		return
	if center_narration.visible:
		center_narration.show_text(plain_body_text, false)
		return
	dialogue_ui.show()
	dialogue_ui.set_text(VNStyleScript.format_dramatic_bbcode(
		plain_body_text, _opt_str(current, "type"), _opt_str(current, "expression"),
		_opt_str(current, "delivery"), bool(p.get("rich_text_fx", true)), p["dialogue_font_color"] == ""
	))
	body_rtl.visible_characters = -1


func _apply_prefs(p: Dictionary, changed_key: String = "") -> void:
	if changed_key in ["init", "reset", "dialogue_height"]:
		dialogue_ui.height_ratio = p["dialogue_height"]
		if changed_key == "dialogue_height":
			return
	if changed_key in ["init", "reset", "stage_density"]:
		_performance.density = p.get("stage_density", "standard")
		_performance.recent.clear()
	if changed_key in ["init", "reset", "background_transitions"]:
		stage_canvas.background_transitions_enabled = bool(p["background_transitions"])
		if not stage_canvas.background_transitions_enabled:
			stage_canvas.finish_background_transition()
		if changed_key == "background_transitions":
			return
	if changed_key in ["reset", "title_cards"]:
		if chapter_card.visible:
			chapter_card.dismiss(true)
		elif _waiting_advance and not _current_page_keys.is_empty() and _chapter_heading_keys.has(_current_page_keys[0]):
			var centered: bool = p["title_cards"] != "off"
			if centered != center_narration.visible:
				var was_read := center_narration.is_read_line if center_narration.visible else dialogue_ui.is_read_line
				_show_reading_text(exec_queue[queue_idx - 1], "", VNStyleScript.adapt_character_color(""), was_read, centered)
				_finish_typing()
		if changed_key == "title_cards":
			return
	if changed_key in ["dialogue_font", "ui_scale", "line_spacing"]:
		_apply_reading_metrics_only(p)
		if changed_key == "dialogue_font":
			_refresh_current_dialogue_text(p)
		return
	if changed_key in ["fps_limit", "reset"]:
		_apply_stage_fps_limit(p)
		if changed_key == "fps_limit":
			return
	stage_canvas.set_speaker_motion_enabled(bool(p.get("speaker_motion_enabled", false)))
	if changed_key == "head_bubble_motion":
		stage_canvas.head_bubble.set_motion_allowed(_head_bubble_motion_allowed())
		return
	if changed_key == "speaker_motion_enabled":
		return
	audio.master_volume = float(p.get("master_vol", 1.0))
	audio.voice_volume = float(p.get("voice_vol", 0.95))
	audio.bgm_volume = float(p.get("bgm_vol", 0.80))
	audio.ambient_volume = float(p.get("ambient_vol", 0.65))
	audio.sfx_volume = float(p.get("sfx_vol", 0.85))
	audio.type_sfx_enabled = bool(p.get("type_sfx", false))
	audio.apply_volume_settings()
	var reduced := bool(p.get("reduce_effects", false))
	if effects.reduce_effects != reduced:
		effects.reduce_effects = reduced
		stage_canvas.set_reduced_effects(reduced)
	stage_canvas.head_bubble.set_motion_allowed(_head_bubble_motion_allowed())
	_apply_stage_aspect(p)
	if changed_key == "fullscreen" and DisplayServer.get_name() != "headless":
		var want_fs: bool = bool(p.get("fullscreen", false))
		var cur_m: int = DisplayServer.window_get_mode()
		if want_fs and cur_m != DisplayServer.WINDOW_MODE_FULLSCREEN:
			DisplayServer.window_set_mode(DisplayServer.WINDOW_MODE_FULLSCREEN)
		elif not want_fs and cur_m == DisplayServer.WINDOW_MODE_FULLSCREEN:
			DisplayServer.window_set_mode(DisplayServer.WINDOW_MODE_WINDOWED)
	if changed_key == "tint_read_text":
		var tr_on: bool = bool(p.get("tint_read_text", true))
		if dialogue_ui != null and dialogue_ui.has_method("set_read_state"):
			dialogue_ui.set_read_state(dialogue_ui.is_read_line, tr_on)
		if center_narration != null and center_narration.has_method("set_read_state"):
			center_narration.set_read_state(center_narration.is_read_line, tr_on)
		return
	if changed_key in ["chars_per_sec", "auto_delay", "skip_unread", "master_vol", "voice_vol", "bgm_vol", "ambient_vol", "sfx_vol", "type_sfx", "stage_aspect", "fullscreen"]:
		return
	if changed_key in ["reading_track", "reset"]:
		_sync_comparison()
	if changed_key in ["rich_text_fx", "reading_track", "reset"]:
		_refresh_current_dialogue_text(p)
		if changed_key != "reset":
			return
	if changed_key == "dialogue_opacity":
		var u_op: float = float(p.get("dialogue_opacity", 0.91))
		UITheme.user_dialogue_opacity = u_op
		UITheme._style_cache.clear()
		if dialogue_ui != null:
			dialogue_ui._apply_styles()
		return
	if not _active_theme_spec.is_empty():
		apply_stage_theme(_active_theme_spec)
	if changed_key == "reset":
		_refresh_current_dialogue_text(p)


func _apply_stage_fps_limit(p: Dictionary) -> void:
	if _fps_before_stage >= 0:
		var limit: int = VNSettingsModalScript.normalize_fps_limit(p.get("fps_limit", 0))
		Engine.max_fps = _fps_before_stage if limit == 0 else limit


func _restore_stage_fps_limit() -> void:
	if _fps_before_stage >= 0:
		Engine.max_fps = _fps_before_stage
		_fps_before_stage = -1


func set_host_return_target(target: String) -> void:
	host_return_label = "返回主界面" if target == "home" else "返回创作工坊"
	if back_studio_btn != null:
		back_studio_btn.text = "⬅ 主界面" if target == "home" else "⬅ 工坊"


func _commit_current_block_read(flush_now: bool = false) -> void:
	for i in range(_current_page_keys.size()):
		discovery.mark_block_read(_current_page_keys[i], flush_now and i == _current_page_keys.size() - 1)
	_current_page_keys.clear()


func start_package(
	path: String, start_scene: String = "", from_studio: bool = false,
	fallback_theme: Dictionary = {}, skip_title: bool = false
) -> bool:
	_current_pack_path = path
	_fix_button.visible = quick_fix.is_valid()
	_from_studio = from_studio
	_skip_eyecatch = skip_title
	_clear_scene_intro()
	curr_scene_id = ""
	_current_page_keys.clear()
	director_bar.visible = false
	pkg = loader.load_package(path)
	if pkg.is_empty():
		title_overlay.visible = false
		dialogue_ui.show()
		dialogue_ui.present("dialogue", "加载失败", UITheme.col("danger"))
		body_rtl.text = "无法打开故事包：" + path + "\n请确认该工程已完成「章节剧本生成」。"
		return false

	if _fps_before_stage < 0:
		_fps_before_stage = Engine.max_fps
	_apply_stage_fps_limit(settings_modal.prefs)
	var manifest: Dictionary = pkg.get("manifest", {})
	if manifest.has("title"):
		DisplayServer.window_set_title(str(manifest["title"]))

	var ext: Dictionary = manifest.get("extensions", {}) if typeof(manifest.get("extensions")) == TYPE_DICTIONARY else {}
	settings_modal.set_package_track(ext.get("n2s.adaptation_mode"))
	_sync_comparison()
	var ui_spec: Dictionary = ext.get("ui_theme", fallback_theme) if typeof(ext.get("ui_theme")) == TYPE_DICTIONARY else fallback_theme
	if ui_spec.is_empty():
		ui_spec = ThemeRegistryScript.default_theme_spec()
	stage_canvas.plugin_host = plugin_host
	if plugin_host != null:
		plugin_host.adopt_bundled_particle_presets(ext)
	apply_stage_theme(ui_spec)

	audio.bind_package(loader, pkg)
	stage_canvas.bind_package(loader, pkg)
	discovery.load_for_package(_pkg_id())
	if plugin_host != null:
		plugin_host.notify_package_started(pkg)
	variables.clear()
	history_stack.clear()
	backlog_entries.clear()
	_backlog_offset = 0

	var scenes: Dictionary = pkg.get("scenes", {})
	_index_chapters(scenes)
	_sorted_scene_ids.clear()
	scene_select.clear()
	var raw_sids: Array = scenes.keys()
	raw_sids.sort()
	for sid in raw_sids:
		var s_str: String = str(sid)
		_sorted_scene_ids.append(s_str)
		scene_select.add_item("%s · %s" % [s_str, _opt_str(scenes[sid], "title")])

	var entry_id: String = start_scene if (start_scene != "" and scenes.has(start_scene)) else str(manifest.get("entry_scene", "sc_0001"))
	if start_scene == "" and not skip_title:
		_open_title_screen()
	else:
		title_overlay.visible = false
		_load_scene(entry_id, 0, not skip_title)
	return true


func _find_cover_texture() -> Texture2D:
	var scenes: Dictionary = pkg.get("scenes", {})
	var entry_id: String = str(pkg.get("manifest", {}).get("entry_scene", "sc_0001"))
	var order: Array = [entry_id] + _sorted_scene_ids
	for sid in order:
		var sc: Dictionary = scenes.get(sid, {})
		for blk in sc.get("blocks", []):
			if typeof(blk) == TYPE_DICTIONARY and _opt_str(blk, "type") == "command" and _opt_str(blk, "command") == "background":
				var tex: Texture2D = loader.load_texture_by_asset_id(pkg, _opt_str(blk, "asset"))
				if tex != null:
					return tex
	return null


func _open_title_screen() -> void:
	_clear_scene_intro()
	_finish_typing()
	_stage_pause_remaining = 0.0
	auto_mode = false
	skip_mode = false
	hud_dock.set_active("auto", false)
	hud_dock.set_active("skip", false)
	hud_dock.set_label("auto", "自动")
	hud_dock.set_label("skip", "快进")
	var latest: Dictionary = SaveSystemScript.find_latest_save(_pkg_id())
	_commit_current_block_read(true)
	title_overlay.configure(pkg, _find_cover_texture(), latest, _from_studio, audio, host_return_label)
	var entry_sc: Dictionary = pkg.get("scenes", {}).get(str(pkg.get("manifest", {}).get("entry_scene", "sc_0001")), {})
	audio.sync_scene_atmosphere_audio(_opt_str(entry_sc, "weather"), _opt_str(entry_sc, "time_of_day"))
	title_overlay.visible = true


func _start_fresh_from_title() -> void:
	title_overlay.visible = false
	curr_scene_id = ""
	variables.clear()
	history_stack.clear()
	backlog_entries.clear()
	_backlog_offset = 0
	var entry_id: String = str(pkg.get("manifest", {}).get("entry_scene", "sc_0001"))
	_load_scene(entry_id, 0, true)


func apply_stage_theme(ui_spec: Dictionary) -> void:
	_active_theme_spec = ui_spec.duplicate(true)
	var stage_ui_scale: float = 1.0
	var u_op: float = float(settings_modal.prefs.get("dialogue_opacity", 0.91))
	UITheme.user_dialogue_opacity = u_op
	UITheme.sfx_hook = audio.play_ui_sfx
	UITheme.apply(ui_spec, stage_ui_scale, bool(settings_modal.prefs.get("reduce_effects", false)))
	VNStyleScript.apply_theme_spec(ui_spec, loader, pkg, stage_ui_scale, u_op)
	_apply_reading_metrics_only(settings_modal.prefs)
	_apply_stage_aspect(settings_modal.prefs)
	settings_modal.refresh_theme_styles()
	audio.apply_theme_sfx(ui_spec, loader, pkg)
	var bg: Color = UITheme.col("bg_primary")
	stage_canvas.bottom_scrim.texture = VNStyleScript.make_vertical_scrim(
		Color(bg.r, bg.g, bg.b, 0.0), Color(bg.r, bg.g, bg.b, 0.55 if UITheme.is_light else 0.68)
	)
	stage_canvas.apply_ui_atmosphere(float(UITheme.lay("vignette")), float(UITheme.lay("grain")))
	for pm in _plugin_modals:
		if is_instance_valid(pm) and pm.has_method("refresh_theme_styles"):
			pm.call("refresh_theme_styles")
	title_overlay.refresh_theme_styles()
	UITheme.broadcast()


static func _opt_str(d: Dictionary, k: String) -> String:
	var v: Variant = d.get(k)
	return "" if v == null else str(v)


func _index_chapters(scenes: Dictionary) -> void:
	_chapter_titles.clear()
	_chapter_heading_keys.clear()
	for chapter in pkg.get("chapters", []):
		var title := _opt_str(chapter, "title").strip_edges()
		var ids: Array = chapter.get("scene_ids", [])
		if ids.is_empty():
			continue
		var first_scene: String = ids.front()
		var scene: Dictionary = scenes.get(first_scene, {})
		var named_chapter := not title.is_empty()
		if named_chapter:
			_chapter_titles[chapter["id"]] = title
		else:
			# Single-chapter imports can carry the source heading only as the first scene title.
			title = _opt_str(scene, "title").strip_edges()
		if title.is_empty():
			continue
		var blocks: Array = scene.get("blocks", [])
		for i in range(blocks.size()):
			var block: Dictionary = blocks[i]
			if block.get("type") not in ["dialogue", "narration", "thought", "choice"]:
				continue
			var line := _opt_str(block, "text").strip_edges()
			var matches_title := line == title or line.lstrip("#").strip_edges() == title
			if matches_title and block.get("type") == "narration" and (named_chapter or block.get("layout") == "center"):
				_chapter_heading_keys[DiscoveryTrackerScript.make_block_key(first_scene, block, i)] = true
			if _opt_str(block, "condition").is_empty():
				break


func _clear_scene_intro() -> void:
	_sentence_continues = false
	_performance.open_page([])
	_finish_typing()
	_scene_intro.clear()
	chapter_card.cancel()
	location_card.hide_now()
	center_narration.hide_now()


func _load_scene(sc_id: String, start_idx: int = 0, show_eyecatch: bool = false) -> void:
	_performance.recent.clear()
	_stage_pause_remaining = 0.0
	_waiting_advance = false
	_clear_scene_intro()
	var scenes: Dictionary = pkg.get("scenes", {})
	if not scenes.has(sc_id):
		_show_ending_card()
		return
	var previous_scene: Dictionary = scenes.get(curr_scene_id, {})
	var previous_chapter := _opt_str(previous_scene, "chapter_id")
	curr_scene_id = sc_id
	discovery.mark_scene_visited(sc_id)
	var scene: Dictionary = scenes[sc_id]
	if plugin_host != null:
		plugin_host.notify_scene_entered(sc_id, scene)
	var entry_blocks: Array = scene.get("blocks", [])
	var dissolve_seconds := 0.0
	if not previous_chapter.is_empty() and start_idx == 0 and not _is_skipping() and not entry_blocks.is_empty():
		var transition: Variant = entry_blocks[0].get("transition")
		if transition is Dictionary and transition.get("type") == "dissolve":
			dissolve_seconds = float(transition.get("duration", 0.8))
	var retained: Array[String] = []
	var prior_span: Variant = previous_scene.get("source_span")
	if start_idx == 0 and dissolve_seconds == 0.0 and prior_span is Dictionary and prior_span.get("from") is String:
		for block in entry_blocks:
			if block.get("command") == "background":
				continue
			var ext: Variant = block.get("extensions")
			if block.get("command") != "show" or not ext is Dictionary or ext.get("n2s.continues_from") != prior_span.from or _opt_str(block, "condition") != "":
				break
			retained.append(_opt_str(block, "character"))
	stage_canvas.clear_stage(dissolve_seconds, retained)
	_apply_atmosphere_at(scene, scene.get("blocks", []), start_idx)

	var s_pos: int = _sorted_scene_ids.find(sc_id)
	if s_pos >= 0:
		scene_select.select(s_pos)

	var locs: Dictionary = pkg.get("locations_by_id", {})
	var loc_id: String = _opt_str(scene, "location_id")
	var loc_name: String = _opt_str(locs.get(loc_id, {}), "display_name") if locs.has(loc_id) else ""
	var sc_title: String = _opt_str(scene, "title")
	var tl: String = _opt_str(scene, "timeline")
	var tl_badge: String = "【追忆】 " if tl == "flashback" else ("【幻境】 " if tl == "imagined" else "")

	var meta_parts: PackedStringArray = PackedStringArray()
	if loc_name != "":
		meta_parts.append(loc_name)
	var tod_s: String = Lighting.label(str(stage_canvas.get_atmosphere()["time_of_day"]))
	if tod_s != "":
		meta_parts.append(tod_s)
	var wea_s: String = str(WEATHER_LABELS.get(_opt_str(scene, "weather"), ""))
	if wea_s != "":
		meta_parts.append(wea_s)
	var sub_str: String = "  ·  ".join(meta_parts)

	if start_idx == 0:
		var chapter_id := _opt_str(scene, "chapter_id")
		_scene_intro = {
			"cards_allowed": show_eyecatch and not _skip_eyecatch and not scene.get("extensions", {}).has("n2s.shot"),
			"chapter": _chapter_titles.get(chapter_id, "") if chapter_id != previous_chapter else "",
			"title": tl_badge + (sc_title if sc_title != "" else loc_name),
			"act": s_pos + 1, "meta": sub_str,
		}

	exec_queue = (scene.get("blocks", []) as Array).duplicate(true)
	queue_idx = clampi(start_idx, 0, exec_queue.size())
	_pump_until_pause()


func _apply_atmosphere_at(scene: Dictionary, blocks: Array, index: int, snapshot: Dictionary = {}) -> void:
	var environment := scene.duplicate()
	environment["time_of_day"] = Lighting.time_before(scene, blocks, index)
	stage_canvas.apply_scene_atmosphere(environment)
	var ambient: Variant = snapshot.get("ambient")
	if not snapshot.has("ambient"):
		for i in range(mini(index, blocks.size()) - 1, -1, -1):
			var block: Dictionary = blocks[i]
			if block.get("command") == "ambient" and _opt_str(block, "condition").is_empty():
				ambient = "" if block.get("action") == "stop" else _opt_str(block, "asset")
				break
	if ambient is String:
		audio.play_ambient(ambient, 0.0)
	else:
		if audio.current_ambient != "":
			audio.stop_ambient()
		audio.sync_scene_atmosphere_audio(_opt_str(environment, "weather"), environment["time_of_day"])


func _entry_card_title() -> String:
	if not _scene_intro.get("cards_allowed", false) or _is_skipping():
		return ""
	var mode: String = settings_modal.prefs["title_cards"]
	var chapter: String = _scene_intro["chapter"]
	if mode != "off" and not chapter.is_empty():
		return chapter
	return _scene_intro["title"] if mode == "scene" else ""


func _present_scene_intro(block: Dictionary, block_idx: int) -> bool:
	var card_title := _entry_card_title()
	var intro := _scene_intro
	_scene_intro = {}
	if not _skip_eyecatch and block.get("type") != "choice":
		call_deferred("_silent_autosave")
	var extensions: Variant = block.get("extensions")
	if _is_skipping() or (extensions is Dictionary and extensions.get("presentation") == "exploration_map"):
		return false
	var heading := _chapter_heading_keys.has(DiscoveryTrackerScript.make_block_key(curr_scene_id, block, block_idx))
	if _uses_center_layout(block, heading):
		stage_canvas.finish_background_transition()
		return false
	if heading:
		return false
	if not card_title.is_empty():
		stage_canvas.finish_background_transition()
		var act_label := "" if card_title == intro["chapter"] else "—  第 %d 幕  —" % intro["act"]
		chapter_card.play(act_label, card_title, intro["meta"], stage_canvas.bg_front.texture)
		return true
	if not str(intro["title"]).is_empty():
		location_card.show_card(intro["title"], intro["meta"])
	return false


func _dismiss_eyecatch_now() -> void:
	chapter_card.dismiss(skip_mode or Input.is_key_pressed(KEY_CTRL))


func _sentence_ready() -> bool:
	return _sentence_continues and _typing_tween == null and _performance.running.is_empty()


func _pump_until_pause() -> void:
	if _stage_pause_remaining > 0.0 or chapter_card.visible:
		return
	choice_overlay.visible = false
	while queue_idx < exec_queue.size():
		if _sentence_continues and _wait_for_movement():
			return
		var blk: Variant = exec_queue[queue_idx]
		queue_idx += 1
		if typeof(blk) != TYPE_DICTIONARY:
			continue
		var cond: String = _opt_str(blk, "condition")
		if cond != "" and not _eval_cond(cond):
			continue
		var btype: String = _opt_str(blk, "type")
		if btype == "command" and _stage_pause_seconds(blk) == 0.0:
			if blk.get("command") == "sfx":
				var sound := _opt_str(blk, "asset").trim_prefix("sfx.")
				if sound in ["footsteps", "sigh", "cloth", "whoosh", "heartbeat", "gasp_surprised", "crowd_noise"] or sound.begins_with("step_"):
					if not _performance.allow_detail("sound:" + sound):
						continue
			elif blk.get("command") == "act" and not _performance.allow_gesture(_opt_str(blk, "character"), _opt_str(blk, "action")):
				continue
		if btype == "effect" and blk.get("effect") in ["screen_shake", "flash"] and blk.get("action") not in ["start", "stop"] and _stage_pause_seconds(blk) == 0.0:
			if not _performance.allow_detail("camera", true):
				continue
		if not _scene_intro.is_empty() and btype in ["dialogue", "narration", "thought", "choice"]:
			if _present_scene_intro(blk, queue_idx - 1):
				return
		var period := Lighting.cue(blk)
		if not period.is_empty() and stage_canvas.change_time_of_day(period, not _is_skipping()):
			location_card.hide_now()
			var environment: Dictionary = stage_canvas.get_atmosphere()
			if audio.current_synth_ambient != "":
				audio.sync_scene_atmosphere_audio(_opt_str(environment, "weather"), period)
		if btype == "command":
			_exec_command(blk)
		elif btype == "effect":
			var er: Dictionary = effects.apply(blk)
			if er.get("resolved") != null and (not _is_skipping() or blk.get("action") != "trigger"):
				stage_canvas.apply_visual_effect(
					str(er["resolved"]), _opt_str(blk, "action"), er.get("params", {}), effects.reduce_effects
				)
		elif btype == "set":
			_exec_set_block(blk)
		elif btype == "restore_stage_internal" or btype == " restore_stage_internal":
			stage_canvas.restore_snapshot(blk["inline_resume"]["stage_before"], exec_queue, queue_idx)
		elif btype == "choice_jump_internal":
			_load_scene(_opt_str(blk, "to"), 0, true)
			return
		elif btype in ["dialogue", "narration", "thought"]:
			_present_text_block(blk, queue_idx - 1)
			# Instant text and skip never create a tween. Drain this sentence in the same loop.
			if _sentence_ready():
				continue
			return
		elif btype == "choice":
			_present_choice_block(blk, queue_idx - 1)
			return
		if btype in ["command", "effect"] and not _is_skipping():
			if not _routes.is_empty():
				# 同类相邻轨迹共用起点，显式停顿、条件和同一角色的后续动作保持顺序。
				while queue_idx < exec_queue.size() and _stage_pause_seconds(blk) == 0.0 and _opt_str(blk, "condition").is_empty():
					var next: Variant = exec_queue[queue_idx]
					if not next is Dictionary or next.get("type") != "command" or next.get("command") != blk.command:
						break
					var key := "n2s.exit" if blk.command == "hide" else "n2s.entrance"
					var ext: Variant = next.get("extensions")
					if not ext is Dictionary or not ext.get(key) is Dictionary or _routes.has(next.get("character")):
						break
					if _opt_str(next, "condition") != "" or not Lighting.cue(next).is_empty() or _stage_pause_seconds(next) > 0.0:
						break
					queue_idx += 1
					_exec_command(next)
				if _routes.size() > 1:
					stage_canvas.space_routes(_routes)
			_route_duration = maxf(_stage_pause_seconds(blk), _route_duration)
			_stage_pause_remaining = _route_duration
			if _stage_pause_remaining > 0.0:
				var actor := _opt_str(blk, "character")
				if _opt_str(blk, "command") == "act":
					if not Direction.visible_actor(stage_canvas.stage_state, actor):
						_stage_pause_remaining = 0.0
						continue
					_reaction_shot = true
					if not _sentence_continues:
						dialogue_ui.hide()
					stage_canvas.focus_character(actor, "")
					stage_canvas.set_camera_focus(actor)
				return

	var scenes: Dictionary = pkg.get("scenes", {})
	var scene: Dictionary = scenes.get(curr_scene_id, {})
	for edge in scene.get("next", []):
		if typeof(edge) == TYPE_DICTIONARY and _eval_cond(_opt_str(edge, "condition")):
			var nxt: String = _opt_str(edge, "to")
			if nxt != "" and scenes.has(nxt):
				_load_scene(nxt, 0, true)
				return
	_show_ending_card()


func _is_skipping() -> bool:
	return _finishing_sentence or skip_mode or Input.is_key_pressed(KEY_CTRL)


func _head_bubble_motion_allowed() -> bool:
	return bool(settings_modal.prefs.get("head_bubble_motion", true)) and not _is_skipping() and not UITheme.reduce_motion and not effects.reduce_effects


static func _stage_pause_seconds(blk: Dictionary) -> float:
	if str(blk.get("type", "")) == "command" and str(blk.get("command", "")) == "wait":
		var wait_dur: Variant = blk.get("duration")
		if typeof(wait_dur) in [TYPE_INT, TYPE_FLOAT]:
			return clampf(float(wait_dur), 0.0, 3.0)
		return 0.5
	var extensions: Variant = blk.get("extensions")
	if not extensions is Dictionary:
		return 0.0
	var duration: Variant = extensions.get("n2s.stage_pause")
	if typeof(duration) not in [TYPE_INT, TYPE_FLOAT]:
		return 0.0
	return clampf(float(duration), 0.0, 2.5)


func _has_stage_pause_before_text() -> bool:
	for idx in range(queue_idx, exec_queue.size()):
		var blk: Variant = exec_queue[idx]
		if not blk is Dictionary:
			continue
		var kind: String = _opt_str(blk, "type")
		if kind in ["dialogue", "narration", "thought", "choice", "choice_jump_internal"]:
			return false
		var ext: Variant = blk.get("extensions")
		if kind == "command" and _opt_str(blk, "command") == "hide" and ext is Dictionary and ext.get("n2s.exit") is Dictionary:
			return true
		if kind in ["command", "effect"] and _stage_pause_seconds(blk) > 0.0:
			return true
	return false


static func _motion_seconds(blk: Dictionary) -> float:
	var trans: Variant = blk.get("transition")
	var duration: Variant = trans.get("duration") if trans is Dictionary else null
	if duration == null:
		duration = blk.get("duration")
	return clampf(float(duration), 0.0, 3.5) if duration != null else 0.3


func _exec_command(blk: Dictionary) -> void:
	var cmd: String = _opt_str(blk, "command")
	var trans: Dictionary = blk.get("transition", {}) if typeof(blk.get("transition")) == TYPE_DICTIONARY else {}
	var t_type: String = _opt_str(trans, "type")
	var t_dur := _motion_seconds(blk) if cmd in ["hide", "move"] else (float(trans.duration) if trans.get("duration") != null else 0.3)
	if cmd in ["show", "hide", "move"] and (_is_skipping() or t_dur <= 0.0):
		t_type = "instant"
	if cmd == "background":
		var duration := 0.0 if _is_skipping() or not _entry_card_title().is_empty() else t_dur
		var bg_asset := _opt_str(blk, "asset")
		var bg_ext: Variant = blk.get("extensions")
		var is_event_cg := bg_ext is Dictionary and bool(bg_ext.get("n2s.event_cg", false))
		if is_event_cg and not Direction.has_illustration(pkg, bg_asset):
			return
		if bg_ext is Dictionary and bg_ext.get("n2s.event_cg_end") and not stage_canvas.event_cg_active and stage_canvas.current_bg_id == bg_asset:
			return
		stage_canvas.set_background(bg_asset, duration, t_type if t_type != "" else "fade", not _scene_intro.is_empty())
		stage_canvas.set_event_cg_mode(is_event_cg, _is_skipping())
		if is_event_cg:
			var cg_id := str(bg_ext.get("n2s.cg_id", bg_asset))
			var cg_title := str(bg_ext.get("n2s.cg_title", ""))
			discovery.record_cg(cg_id, bg_asset, cg_title, curr_scene_id)
	elif cmd == "item_popup":
		var ip_asset := _opt_str(blk, "asset")
		if not Direction.has_illustration(pkg, ip_asset):
			return
		var ip_ext: Variant = blk.get("extensions")
		var ip_id := str(ip_ext.get("n2s.item_id", ip_asset)) if ip_ext is Dictionary else ip_asset
		var ip_label := str(ip_ext.get("n2s.item_label", ip_asset)) if ip_ext is Dictionary else ip_asset
		var ip_desc := str(ip_ext.get("n2s.item_description", "")) if ip_ext is Dictionary else ""
		stage_canvas.show_item_popup(ip_asset, ip_label, ip_desc, _is_skipping())
		discovery.record_item(ip_id, ip_asset, ip_label, curr_scene_id)
	elif cmd == "music":
		var music_fade: float = 0.6 if blk.get("fade") == null else float(blk["fade"])
		if _is_skipping():
			music_fade = 0.0
		if _opt_str(blk, "action") == "stop":
			audio.stop_bgm(music_fade)
		else:
			audio.play_bgm(_opt_str(blk, "asset"), music_fade)
	elif cmd == "ambient":
		if _opt_str(blk, "action") == "stop":
			audio.stop_ambient()
		else:
			audio.play_ambient(_opt_str(blk, "asset"))
	elif cmd == "sfx":
		audio.trigger_sfx(_opt_str(blk, "asset"))
	elif cmd == "show" or cmd == "move":
		var cid_s: String = _opt_str(blk, "character")
		var previous: Dictionary = stage_canvas.stage_state.get(cid_s, {})
		var is_bs: bool = bool(previous.get("backstage", false)) if cmd == "move" else bool(blk.get("backstage", false))
		var ext: Variant = blk.get("extensions")
		var anonymous: bool = is_bs or (ext is Dictionary and bool(ext.get("n2s.anonymous", false)))
		if cmd == "move":
			anonymous = is_bs or bool(previous.get("anonymous", false))
		var var_s: String = _opt_str(blk, "variant")
		var exp_s: String = _opt_str(blk, "expression")
		var pos_code: String = _opt_str(blk, "to_position") if cmd == "move" else _opt_str(blk, "position")
		var motion: Variant = ext.get("n2s.entrance") if ext is Dictionary and cmd == "show" else null
		var timed_entry := motion is Dictionary and previous.is_empty() and not is_bs
		stage_canvas.show_or_update_character(
			cid_s, pos_code, exp_s, var_s, _opt_str(blk, "facing"),
			is_bs, _opt_str(blk, "from_position"),
			"instant" if timed_entry else (t_type if t_type != "" else ("slide" if cmd == "move" else "fade")), t_dur, anonymous,
			ext.get("n2s.position") if ext is Dictionary else null
		)
		if stage_canvas.stage_state.has(cid_s):
			stage_canvas.stage_state[cid_s].masked_by_show = previous.get("masked_by_show", false) if cmd == "move" else anonymous
		if timed_entry and Direction.visible_actor(stage_canvas.stage_state, cid_s):
			_begin_stage_route(cid_s, motion, false)
		if cmd == "show":
			discovery.record_character(cid_s, not anonymous, curr_scene_id, var_s, exp_s)
	elif cmd == "expression":
		stage_canvas.set_character_expression(_opt_str(blk, "character"), _opt_str(blk, "expression"))
	elif cmd == "hide":
		var cid := _opt_str(blk, "character")
		var ext: Variant = blk.get("extensions")
		var route: Variant = ext.get("n2s.exit") if ext is Dictionary else null
		if route is Dictionary:
			if not Direction.visible_actor(stage_canvas.stage_state, cid) or not _begin_stage_route(cid, route, true):
				stage_canvas.hide_character(cid, "", "instant", 0.0)
		else:
			stage_canvas.hide_character(cid, _opt_str(blk, "to_position"), t_type, t_dur)
	elif cmd == "act":
		var ext: Variant = blk.get("extensions")
		var strength := str(ext.get("n2s.intensity", "normal")) if ext is Dictionary else "normal"
		stage_canvas.play_action(_opt_str(blk, "character"), _opt_str(blk, "action"), _is_skipping(), strength)


func _begin_stage_route(cid: String, motion: Dictionary, departing: bool) -> bool:
	if _is_skipping():
		return false
	var total_ms := 0
	for step in motion.get("steps", []):
		total_ms += int(step.duration_ms)
	if total_ms <= 0:
		return false
	_route_duration = maxf(_route_duration, total_ms / 1000.0)
	_routes[cid] = {"motion": motion, "duration": total_ms / 1000.0, "departing": departing}
	return true


func _capture_stage_with_music() -> Dictionary:
	var snapshot: Dictionary = stage_canvas.capture_snapshot()
	snapshot["bgm"] = audio.current_bgm
	snapshot["ambient"] = null if audio.current_synth_ambient != "" else audio.current_ambient
	return snapshot


func _restore_music(snapshot: Dictionary, until_index: int) -> void:
	if snapshot.has("bgm"):
		var saved_music: String = _opt_str(snapshot, "bgm")
		audio.play_bgm(saved_music, 0.0)
		if audio.current_bgm != saved_music:
			audio.stop_bgm(0.0)
		return
	# 旧存档按已执行的本幕配乐指令恢复。
	audio.stop_bgm(0.0)
	for index in range(mini(until_index, exec_queue.size())):
		var blk: Variant = exec_queue[index]
		if typeof(blk) == TYPE_DICTIONARY and blk.get("command") == "music" and _eval_cond(_opt_str(blk, "condition")):
			if blk.get("action") == "stop":
				audio.stop_bgm(0.0)
			else:
				audio.play_bgm(_opt_str(blk, "asset"), 0.0)


func _uses_center_layout(blk: Dictionary, chapter_heading: bool) -> bool:
	if chapter_heading:
		return settings_modal.prefs["title_cards"] != "off"
	return blk.get("type") == "narration" and blk.get("layout") == "center"


func _independent_line(block: Dictionary, index: int) -> bool:
	var voices: Dictionary = pkg.get("voice_map", {})
	var block_key := DiscoveryTrackerScript.make_block_key(curr_scene_id, block, index)
	return voices.has(_opt_str(block, "id")) or voices.has(block_key) or _chapter_heading_keys.has(block_key)


func _can_share_narration_page(block: Dictionary, index: int, sentence: bool = false) -> bool:
	if block.get("type") != "narration" or _opt_str(block, "id").is_empty() or _opt_str(block, "text").is_empty():
		return false
	if not _opt_str(block, "condition").is_empty() or _opt_str(block, "layout") not in ["", "default"]:
		return false
	if not sentence:
		for key in ["actor", "target", "expression", "event_summary"]:
			if not _opt_str(block, key).is_empty():
				return false
		if _opt_str(block, "action") not in ["", "none"]:
			return false
	var extensions: Variant = block.get("extensions", {})
	if not extensions is Dictionary:
		return false
	for key in extensions:
		if key not in ["n2s.direction", "n2s.verbatim_gap"]:
			return false
	for key in Direction.cue(block):
		if key != "performances" and key != ("sentence_join" if sentence else "join_previous"):
			return false
	return not _independent_line(block, index)


func _continues_sentence(left: Dictionary) -> bool:
	# Keep the original queue intact so timed routes, sounds and pauses run at the seam.
	if queue_idx < 1 or not _can_share_narration_page(left, queue_idx - 1, true):
		return false
	var commands := []
	for i in range(queue_idx, exec_queue.size()):
		var next: Variant = exec_queue[i]
		if not next is Dictionary:
			return false
		var trigger: bool = next.get("type") == "effect" and next.get("action") == "trigger"
		if trigger or (next.get("type") == "command" and next.get("command") in ["show", "move", "hide", "act", "expression", "sfx"]):
			if _opt_str(next, "id").is_empty() or next.get("condition") or not Lighting.cue(next).is_empty():
				return false
			commands.append(next.id)
			continue
		var join: Variant = Direction.cue(next).get("sentence_join")
		return (join is Dictionary and join.get("previous") == left.id
			and join.get("after_chars") == left.text.length() and join.get("commands") == commands
			and _can_share_narration_page(next, i, true)
			and dialogue_ui.can_fit_narration(plain_body_text + next.text))
	return false


func _read_page(first: Dictionary, first_index: int) -> Array[Dictionary]:
	var page: Array[Dictionary] = [first]
	var cue := ReadingTracks.brief(first)
	if queue_idx == first_index + 1 and not cue.is_empty():
		# Keep the same source interval when the reader switches tracks mid-page.
		if cue.get("group") == first.get("id", "") and not first.get("condition") and not _independent_line(first, first_index):
			for i in range(queue_idx, exec_queue.size()):
				var line: Dictionary = exec_queue[i]
				if ReadingTracks.brief(line).get("group") != first.id:
					break
				if line.get("condition") or _independent_line(line, i):
					page.clear()
					break
				page.append(line)
			if not page.is_empty():
				queue_idx = first_index + page.size()
				return page
		# Direct seeks and voiced lines need a readable source even without the group head.
		var source := first.duplicate(true)
		source.extensions.erase("n2s.brief")
		return [source]
	# Test/director previews may present a block outside the execution queue.
	if queue_idx != first_index + 1 or not _can_share_narration_page(first, first_index):
		return page
	var page_text := _opt_str(first, "text")
	while queue_idx < exec_queue.size():
		var next_block: Variant = exec_queue[queue_idx]
		if not next_block is Dictionary or Direction.cue(next_block).get("join_previous") != page.back()["id"]:
			break
		if not _can_share_narration_page(next_block, queue_idx):
			break
		page_text += _opt_str(next_block, "text")
		if not dialogue_ui.can_fit_narration(page_text):
			break
		page.append(next_block)
		queue_idx += 1
	return page


func _present_text_block(blk: Dictionary, blk_idx: int) -> void:
	if not _sentence_continues:
		history_stack.append({
			"scene_id": curr_scene_id,
			"exec_queue": exec_queue.duplicate(true),
			"queue_idx": blk_idx,
			"stage": _capture_stage_with_music(),
			"variables": variables.duplicate(true),
			"backlog_end": _backlog_offset + backlog_entries.size(),
		})
		if history_stack.size() > 80:
			history_stack.pop_front()
		plain_body_text = ""
		_current_page_keys.clear()
		_current_page_blocks.clear()
		_performance.page_number += 1
	var snap_entry: Dictionary = history_stack.back()
	var prefix_length := plain_body_text.length()

	var btype: String = _opt_str(blk, "type")
	var spk: String = _opt_str(blk, "speaker")
	if spk == "":
		spk = _opt_str(blk, "actor")
	var expr: String = _opt_str(blk, "expression")
	var act: String = _opt_str(blk, "action")
	var text_str: String = _opt_str(blk, "text")
	var page := _read_page(blk, blk_idx)

	var chars_by_id: Dictionary = pkg.get("characters_by_id", {})
	var c_spec: Dictionary = chars_by_id.get(spk, {})
	var disp_override: String = _opt_str(blk, "display_name_override")
	var ext: Variant = blk.get("extensions")
	var st_cur: Dictionary = stage_canvas.stage_state.get(spk, {})
	var anon_spk: bool = bool(st_cur.get("masked_by_show", false)) or bool(st_cur.get("backstage", false)) or (ext is Dictionary and bool(ext.get("n2s.anonymous", false))) or disp_override.find("?") != -1 or disp_override.find("？") != -1
	var real_name: String = _opt_str(c_spec, "display_name")
	var disp_name: String = disp_override if disp_override != "" else real_name
	if anon_spk and disp_name == real_name:
		disp_name = _opt_str(c_spec, "default_anonymous_label")
		if disp_name in ["", real_name]:
			disp_name = "？？？"
	if btype == "thought" and disp_name != "":
		disp_name += " · 心声"

	if spk != "" and btype != "narration":
		discovery.record_character(spk, not anon_spk, curr_scene_id, str(st_cur.get("variant", "default")), expr)
		if not st_cur.is_empty():
			st_cur["anonymous"] = anon_spk
	var focus_cid := Direction.focus_character(blk, stage_canvas.stage_state, spk)
	audio.stop_voice()
	var blk_id_v: String = _opt_str(blk, "id")
	var vst: AudioStream = loader.resolve_voice_stream(pkg, curr_scene_id, blk_id_v)
	if vst == null and plugin_host != null and plugin_host.voice_provider != null and btype == "dialogue":
		if (plugin_host.voice_provider as Object).has_method("synthesize_voice"):
			vst = (plugin_host.voice_provider as Object).call("synthesize_voice", text_str, spk, expr)
	if vst == null and btype == "dialogue" and not anon_spk and not _is_skipping() and settings_modal.prefs.get("interjections", false) and ("！" in text_str or "!" in text_str) and _performance.allow_detail("interjection"):
		vst = ProceduralAudio.interjection(expr, _opt_str(c_spec, "description") + _opt_str(c_spec, "persona"))
	if vst != null:
		audio.play_voice_stream(vst)
	if plugin_host != null:
		for line in page:
			plugin_host.notify_block_presented(line, spk)
	stage_canvas.set_think_mask(btype == "thought")
	if focus_cid != spk and not expr.is_empty():
		stage_canvas.set_character_expression(spk, expr)
	stage_canvas.focus_character(focus_cid, expr if focus_cid == spk else "")
	stage_canvas.set_camera_focus(focus_cid)
	if spk != "" and act != "" and _performance.allow_gesture(spk, act):
		stage_canvas.play_action(spk, act, _is_skipping())

	var was_read := not _sentence_continues or dialogue_ui.is_read_line
	_current_page_blocks.append_array(page.duplicate(true))
	for i in range(page.size()):
		var line: Dictionary = page[i]
		var key := DiscoveryTrackerScript.make_block_key(curr_scene_id, line, blk_idx + i)
		_current_page_keys.append(key)
		was_read = was_read and discovery.is_block_read(key)
		var stage_txt := ReadingTracks.text(line, "stage_condensed")
		var verb_txt := ReadingTracks.text(line, "faithful")
		var disp_txt := _display_block_text(line)
		plain_body_text += disp_txt
		backlog_entries.append({
			"scene_id": curr_scene_id, "block_id": _opt_str(line, "id"),
			"speaker": disp_name if btype != "narration" else "",
			"text": disp_txt, "stage_text": stage_txt, "verbatim_text": verb_txt,
			"brief_text": ReadingTracks.text(line, "stage_brief"),
			"snapshot": snap_entry,
		})
		if backlog_entries.size() > 120:
			backlog_entries.pop_front()
			_backlog_offset += 1
	if skip_mode and not bool(settings_modal.prefs.get("skip_unread", false)) and not was_read:
		skip_mode = false
		hud_dock.set_active("skip", false)
		hud_dock.set_label("skip", "快进")
	var use_center := _uses_center_layout(blk, _chapter_heading_keys.has(_current_page_keys[0]))
	_performance_focus = "" if use_center else focus_cid

	if use_center:
		stage_canvas.hide_head_bubble()
	else:
		_present_bubble(focus_cid, blk.get("delivery") in ["shout", "roar", "sob", "tremble"])

	var accent := VNStyleScript.adapt_character_color("" if anon_spk else _opt_str(c_spec, "name_color"))
	_performance.open_page(page, settings_modal.prefs.reading_track)
	_sentence_continues = queue_idx == blk_idx + page.size() and _continues_sentence(page.back())
	_show_reading_text(blk, disp_name, accent, was_read, use_center, prefix_length)
	_silent_page(blk)
	_waiting_advance = true
	_reset_auto_wait()


func _show_reading_text(blk: Dictionary, speaker: String, accent: Color, was_read: bool, centered: bool, prefix_length: int = 0) -> void:
	if _typing_tween != null:
		_typing_tween.kill()
		_typing_tween = null
		dialogue_ui.set_typing(false)
	# UIDialogue surrounds thoughts with a pair of presentation-only parentheses.
	_text_prefix_chars = 1 if not centered and blk.get("type") == "thought" else prefix_length
	var prefs: Dictionary = settings_modal.prefs
	var tint: bool = prefs["tint_read_text"]
	dialogue_ui.visible = not centered
	if centered:
		location_card.hide_now()
		center_narration.set_read_state(was_read, tint)
		center_narration.show_text(plain_body_text, not _is_skipping())
		if not _performance.cues.is_empty():
			_start_typing(float(prefs["chars_per_sec"]), true)
	else:
		center_narration.hide_now()
		dialogue_ui.present(blk["type"], speaker, accent)
		dialogue_ui.set_read_state(was_read, tint)
		dialogue_ui.set_text(VNStyleScript.format_dramatic_bbcode(
			plain_body_text, blk["type"], _opt_str(blk, "expression"), _opt_str(blk, "delivery"),
			prefs["rich_text_fx"], prefs["dialogue_font_color"] == ""
		))
		var cps := float(prefs["chars_per_sec"])
		if blk.get("type") == "narration" and _performance.cues.is_empty() and cps == VNSettingsModalScript.DEFAULT_TEXT_CPS:
			cps = maxf(cps, (plain_body_text.length() - prefix_length) / 2.0)
		_start_typing(cps, false, prefix_length)


func _start_typing(cps: float, centered: bool = false, prefix_length: int = 0) -> void:
	_typing_center = centered
	var total: int = plain_body_text.length() if centered else body_rtl.get_total_character_count()
	if total == 0 or cps >= VNSettingsModalScript.INSTANT_TEXT_CPS or _is_skipping():
		body_rtl.visible_characters = -1
		_performance.reveal(plain_body_text.length() - prefix_length, _apply_performance_step, _is_skipping())
		return
	if centered:
		center_narration.label.visible_characters = 0
	else:
		body_rtl.visible_characters = prefix_length
	dialogue_ui.set_typing(true)
	_typing_tween = create_tween()
	var duration: float = float(total - prefix_length) / maxf(10.0, cps)
	_typing_tween.tween_method(_reveal_typed_chars, float(prefix_length), float(total), duration)
	_typing_tween.finished.connect(_finish_typing.bind(false))


func _reveal_typed_chars(progress: float) -> void:
	var shown: int = floori(progress)
	if _typing_center:
		if center_narration.label.visible_characters == shown:
			return
		center_narration.label.visible_characters = shown
	else:
		if body_rtl.visible_characters == shown:
			return
		body_rtl.visible_characters = shown
	_performance.reveal(shown - _text_prefix_chars, _apply_performance_step, _is_skipping())
	audio.play_type_tick()


func _finish_typing(instant: bool = true) -> void:
	if _typing_tween != null:
		if _typing_tween.is_running():
			_typing_tween.kill()
		_typing_tween = null
		body_rtl.visible_characters = -1
		if _typing_center:
			center_narration.label.visible_characters = -1
		_performance.reveal(plain_body_text.length(), _apply_performance_step, _is_skipping())
		dialogue_ui.set_typing(false)
	if (_sentence_continues and instant) or (_sentence_ready() and not _any_modal_open()):
		if instant:
			_performance.settle(_apply_performance_step)
		_finishing_sentence = instant
		_stage_pause_remaining = 0.0
		_pump_until_pause()
		_finishing_sentence = false


func _present_bubble(actor: String, emphatic: bool = false) -> void:
	var state: Dictionary = stage_canvas.stage_state.get(actor, {})
	var mood := _opt_str(state, "expression")
	var strong := emphatic or mood in ["angry", "surprised", "afraid", "hurt", "sad"]
	if Direction.visible_actor(stage_canvas.stage_state, actor) and not stage_canvas.event_cg_active and _performance.allow_detail("bubble:" + actor + (":" + mood if strong else ""), strong):
		stage_canvas.show_head_bubble(actor, _head_bubble_motion_allowed())
	else:
		stage_canvas.hide_head_bubble()


func _apply_performance_step(actor: String, step: Dictionary, silent: bool) -> void:
	if not Direction.visible_actor(stage_canvas.stage_state, actor):
		return
	if step.get("expression") is String:
		stage_canvas.set_character_expression(actor, step.expression)
		if actor == _performance_focus and not silent:
			_present_bubble(actor)
	if step.get("action") is String and (silent or _performance.allow_gesture(actor, step.action)):
		stage_canvas.play_action(actor, step.action, silent, str(step.get("intensity", "normal")))


func _present_choice_block(blk: Dictionary, blk_idx: int) -> void:
	_finish_typing()
	stage_canvas.hide_head_bubble()
	_waiting_advance = false
	if skip_mode:
		skip_mode = false
		hud_dock.set_active("skip", false)
		hud_dock.set_label("skip", "快进")
	if not _skip_eyecatch:
		call_deferred("_silent_autosave")

	var pre_snap: Dictionary = _capture_stage_with_music()
	discovery.save_checkpoint("choice:%s:%d" % [curr_scene_id, blk_idx], curr_scene_id, blk_idx, pre_snap, variables)
	var visible_opts: Array = []
	var view_opts: Array = []
	for opt in blk.get("options", []):
		if typeof(opt) != TYPE_DICTIONARY:
			continue
		var allowed: bool = _eval_cond(_opt_str(opt, "condition"))
		var hint: String = _opt_str(opt, "disabled_hint")
		var metadata: Variant = opt.get("extensions")
		var completion: String = _opt_str(metadata, "completed_variable") if metadata is Dictionary else ""
		var completed: bool = completion != "" and bool(variables.get(completion, false))
		if not allowed and hint == "" and not completed:
			continue
		var raw_otxt: String = _opt_str(opt, "text")
		var is_canon: bool = (_opt_str(opt, "lineage") == "canon")
		var badge: String = "" if raw_otxt.begins_with("【") else ("【原著轨迹】 " if is_canon else "【改命分支】 ")
		visible_opts.append(opt)
		view_opts.append({
			"text": badge + raw_otxt, "lineage": "canon" if is_canon else "derived",
			"allowed": allowed, "hint": hint, "id": _opt_str(opt, "id"), "label": raw_otxt,
			"to": _opt_str(opt, "to"), "extensions": opt.get("extensions", {}),
			"completed": completed,
		})
	_pending_choice = {"options": visible_opts, "snap": pre_snap, "idx": blk_idx}
	var custom_view: Control
	var config: Variant = blk.get("extensions")
	if plugin_host != null and config is Dictionary:
		var presentation: String = _opt_str(config, "presentation")
		if presentation != "":
			var pending: Dictionary = _pending_choice
			var choose := func(index: int) -> void:
				if choice_panel.visible and is_same(pending, _pending_choice):
					_on_choice_index(index)
			custom_view = plugin_host.build_choice_view(presentation, config, view_opts, choose)
	choice_panel.set_prompt(_opt_str(blk, "prompt"))
	var fullscreen_map: bool = config is Dictionary and config.get("presentation") == "exploration_map"
	choice_panel.set_options(view_opts, custom_view, fullscreen_map)
	audio.play_ui_sfx("choice")
	choice_panel.open()


func _on_choice_index(index: int) -> void:
	if bool(_pending_choice.get("ending", false)):
		var entries: Array = _pending_choice.get("entries", [])
		if index < 0 or index >= entries.size():
			return
		choice_panel.close()
		_pending_choice = {}
		match str(entries[index].get("id", "")):
			"replay":
				_start_fresh_from_title()
			"title":
				_open_title_screen()
			"studio":
				_on_exit_pressed()
		return
	var opts: Array = _pending_choice.get("options", [])
	if index < 0 or index >= opts.size():
		return
	var opt: Dictionary = opts[index]
	if not _eval_cond(_opt_str(opt, "condition")):
		return
	var pending: Dictionary = _pending_choice
	_pending_choice = {}
	_on_choice_selected(opt, pending.get("snap", {}), int(pending.get("idx", 0)))


func _on_choice_selected(opt: Dictionary, pre_snap: Dictionary, choice_idx: int) -> void:
	history_stack.append({
		"scene_id": curr_scene_id,
		"exec_queue": exec_queue.duplicate(true),
		"queue_idx": choice_idx,
		"stage": pre_snap,
		"variables": variables.duplicate(true),
		"backlog_end": _backlog_offset + backlog_entries.size(),
	})
	choice_overlay.visible = false
	var oid: String = _opt_str(opt, "id")
	if oid != "":
		variables[oid] = true
		discovery.mark_option_chosen(oid)
	for flg in opt.get("flags", []):
		if str(flg) != "":
			variables[str(flg)] = true
	if typeof(opt.get("set")) == TYPE_DICTIONARY:
		_apply_set_map(opt["set"])
	if plugin_host != null:
		plugin_host.notify_choice_selected(opt)
		plugin_host.notify_variables_changed(variables)

	var to_sc: String = _opt_str(opt, "to")
	var inlines: Variant = opt.get("blocks")
	if inlines is Array and not inlines.is_empty():
		_insert_inline_route(opt, queue_idx, _opt_str(exec_queue[choice_idx], "id"), pre_snap)
	elif to_sc != "":
		_load_scene(to_sc, 0, true)
		return
	_pump_until_pause()


func _insert_inline_route(opt: Dictionary, index: int, choice_id: String, pre_snap: Dictionary) -> void:
	var route: Array = opt.blocks.duplicate(true)
	var to := _opt_str(opt, "to")
	var resume := {"choice_id": choice_id, "stage_before": pre_snap}
	var end := {"type": "choice_jump_internal" if to != "" else "restore_stage_internal", "inline_resume": resume}
	if not to.is_empty():
		end["to"] = to
	route.append(end)
	for i in range(route.size()):
		exec_queue.insert(index + i, route[i])


func step_forward() -> void:
	if _any_modal_open() or choice_overlay.visible:
		return
	if eyecatch_overlay.visible:
		_dismiss_eyecatch_now()
		return
	if _ui_hidden:
		_toggle_hide_ui()
		return
	if _typing_tween != null or _sentence_continues:
		_finish_typing()
		_performance.settle(_apply_performance_step)
		stage_canvas.finish_motion()
		return
	if _stage_pause_remaining > 0.0:
		_stage_pause_remaining = 0.0
		_pump_until_pause()
		return
	if not _waiting_advance:
		return
	_brief_remaining = -1.0
	_performance.settle(_apply_performance_step)
	_performance.open_page([])
	if stage_canvas.is_item_popup_visible():
		stage_canvas.dismiss_item_popup(_is_skipping())
	_waiting_advance = false
	_commit_current_block_read(false)
	center_narration.hide_now()

	if not _wait_for_movement():
		_pump_until_pause()


func _wait_for_movement() -> bool:
	if _has_stage_pause_before_text():
		return false
	var motion_seconds := 0.0
	while queue_idx < exec_queue.size():
		var peek: Variant = exec_queue[queue_idx]
		if typeof(peek) == TYPE_DICTIONARY and _opt_str(peek, "type") == "choice_jump_internal":
			queue_idx += 1
			_load_scene(_opt_str(peek, "to"), 0, true)
			return true
		if typeof(peek) == TYPE_DICTIONARY and _opt_str(peek, "type") == "command" and _opt_str(peek, "command") in ["hide", "move"]:
			# Commands with conditions or atmosphere cues belong to the ordinary execution path.
			if not _opt_str(peek, "condition").is_empty() or not Lighting.cue(peek).is_empty():
				break
			queue_idx += 1
			var current: Dictionary = stage_canvas.stage_state.get(_opt_str(peek, "character"), {})
			_exec_command(peek)
			if current.is_empty() or current.get("backstage", false):
				continue
			if peek.command == "move" and (not peek.get("to_position") or peek.to_position == current.position) and not peek.get("extensions", {}).has("n2s.position"):
				continue
			var trans: Variant = peek.get("transition")
			if not trans is Dictionary or trans.get("type") not in ["instant", "cut", "none"]:
				motion_seconds = maxf(motion_seconds, _motion_seconds(peek))
		else:
			break
	if motion_seconds > 0.0 and not _is_skipping():
		_stage_pause_remaining = motion_seconds
		return true
	return false


func step_backward() -> void:
	var between := not _waiting_advance and _stage_pause_remaining > 0.0
	var index := history_stack.size() - (1 if chapter_card.visible or between else 2)
	while index >= 0:
		var prev: Dictionary = history_stack[index]
		var block: Dictionary = prev.exec_queue[prev.queue_idx]
		if block.get("type") != "narration" or not _display_block_text(block).is_empty():
			history_stack.resize(index)
			_restore_history_entry(prev)
			return
		index -= 1


func _restore_history_entry(entry: Dictionary) -> void:
	_performance.recent.clear()
	_brief_remaining = -1.0
	_stage_pause_remaining = 0.0
	_clear_scene_intro()
	curr_scene_id = str(entry["scene_id"])
	exec_queue = (entry["exec_queue"] as Array).duplicate(true)
	queue_idx = int(entry["queue_idx"])
	variables = (entry["variables"] as Dictionary).duplicate(true)
	var end := int(entry.get("backlog_end", 0))
	_backlog_offset = mini(_backlog_offset, end)
	var keep_len: int = end - _backlog_offset
	while backlog_entries.size() > keep_len:
		backlog_entries.pop_back()
	var sc: Dictionary = pkg.get("scenes", {}).get(curr_scene_id, {})
	_apply_atmosphere_at(sc, exec_queue, queue_idx, entry["stage"])
	stage_canvas.restore_snapshot(entry["stage"], exec_queue, queue_idx)
	_restore_music(entry["stage"], queue_idx)
	_restore_reading_page()


func _restore_reading_page() -> void:
	_finishing_sentence = true
	_pump_until_pause()
	_finishing_sentence = false


func _on_stage_gui_input(event: InputEvent) -> void:
	if event is InputEventMouseButton and event.pressed:
		if event.button_index in [MOUSE_BUTTON_WHEEL_UP, MOUSE_BUTTON_WHEEL_DOWN]:
			var pointer: Vector2 = stage_viewport.get_global_transform() * event.position
			if body_rtl.get_v_scroll_bar().is_visible_in_tree() and body_rtl.get_global_rect().has_point(pointer):
				# Keep the wheel in the text area even after it reaches the first or last line.
				return
		if event.button_index == MOUSE_BUTTON_LEFT:
			step_forward()
		elif event.button_index == MOUSE_BUTTON_RIGHT:
			_toggle_hide_ui()
		elif event.button_index == MOUSE_BUTTON_WHEEL_UP:
			if not backlog_overlay.visible:
				_toggle_backlog()
		elif event.button_index == MOUSE_BUTTON_WHEEL_DOWN:
			step_forward()


func _unhandled_input(event: InputEvent) -> void:
	if not is_visible_in_tree():
		return
	if event is InputEventKey and event.pressed and not event.echo:
		if title_overlay.visible:
			if event.keycode == KEY_ESCAPE and _from_studio:
				_on_exit_pressed()
			return
		if event.keycode == KEY_ESCAPE:
			if _any_modal_open():
				return
			elif _ui_hidden:
				_toggle_hide_ui()
			else:
				_open_settings()
		elif event.keycode in [KEY_SPACE, KEY_ENTER, KEY_KP_ENTER, KEY_RIGHT]:
			step_forward()
		elif event.keycode == KEY_LEFT:
			step_backward()
		elif event.keycode == KEY_E:
			_edit_line()
		elif event.keycode == KEY_H:
			_toggle_hide_ui()
		elif event.keycode == KEY_B:
			_toggle_backlog()
		elif event.keycode == KEY_F:
			_open_flowchart()
		elif event.keycode in [KEY_TAB, KEY_C]:
			_open_codex()
		elif event.keycode == KEY_M:
			_open_mod_manager()
		elif event.keycode == KEY_A:
			_toggle_auto()
		elif event.keycode == KEY_V:
			if not _any_modal_open():
				_toggle_reading_track(event.shift_pressed)
		elif event.keycode == KEY_F5:
			quick_save()
		elif event.keycode == KEY_F9:
			quick_load()


func _edit_line() -> void:
	if not quick_fix.is_valid() or _any_modal_open() or not _waiting_advance or _current_page_blocks.is_empty() or choice_overlay.visible:
		return
	var line := _current_page_blocks[0]
	var targets: Array[Dictionary] = []
	for block in _current_page_blocks:
		var refs: Array = block.get("source_refs", [])
		if not refs.is_empty() and refs[0].get("segment") != null and not block.has("inline_resume"):
			targets.append(block)
	if targets.is_empty():
		_flash_toast("该句无法定位到工坊原文")
		return
	if auto_mode:
		_toggle_auto()
	if skip_mode:
		_toggle_skip()
	var modal := UIModal.new("快修此句", _opt_str(targets[0], "text").left(50), "pencil", Vector2(660, 460))
	_fix_dialog = modal
	modal.z_index = 47
	add_child(modal)
	modal.closed.connect(modal.queue_free)
	var context := UITheme.label("", "text_muted", "font_size_hud")
	context.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	var nearby := PackedStringArray()
	for direction in [-1, 1]:
		var start: int = history_stack.back().queue_idx - 1 if direction < 0 and not history_stack.is_empty() else queue_idx
		for i in range(start, -1 if direction < 0 else exec_queue.size(), direction):
			var other: Dictionary = exec_queue[i]
			if other.get("type") == "choice" or other.has("inline_resume"):
				break
			if other.get("type") in ["dialogue", "thought", "narration"] and (_opt_str(other, "condition").is_empty() or _eval_cond(other.condition)):
				nearby.append(("上句 · " if direction < 0 else "下句 · ") + _opt_str(other, "text").left(45))
				break
	context.text = "\n".join(nearby)
	if not nearby.is_empty():
		modal.body.add_child(context)
	else:
		context.free()
	var target := OptionButton.new()
	target.fit_to_longest_item = false
	for i in range(targets.size()):
		var excerpt := _opt_str(targets[i], "text")
		target.add_item("%d · %s" % [i + 1, excerpt.left(36)])
		target.set_item_tooltip(i, excerpt)
	var source_field := UIField.new("本页原句", target)
	modal.body.add_child(source_field)
	source_field.visible = targets.size() > 1
	target.item_selected.connect(func(index: int) -> void:
		modal.set_title("快修此句", _opt_str(targets[index], "text").left(50))
	)
	var picker := OptionButton.new()
	modal.body.add_child(UIField.new("选择一项修改", picker))
	var choices: Array[Dictionary] = []
	if line.get("type") in ["dialogue", "thought"]:
		var inner: bool = line.get("type") == "thought"
		var role := "心声归属" if inner else "说话人"
		if line.get("speaker") != "char_unknown":
			picker.add_item(role + " · 暂不确认")
			choices.append({"op":"set_speaker", "value":"char_unknown"})
		for cid in pkg.characters_by_id:
			if cid == line.get("speaker") or cid == "char_unknown":
				continue
			picker.add_item(role + " · " + str(pkg.characters_by_id[cid].get("display_name", cid)))
			choices.append({"op":"set_speaker", "value":cid})
		picker.add_item("类型 · 改为对白" if inner else "类型 · 改为心声")
		choices.append({"op":"set_block_type", "value":"dialogue" if inner else "thought"})
	var labels := {"expression":"表情", "action":"动作", "presence":"出场"}
	var options := {
		"expression":{"neutral":"平静", "happy":"开心", "sad":"难过", "angry":"生气", "surprised":"惊讶", "serious":"严肃"},
		"action":{"none":"无", "nod":"点头", "shake_head":"摇头", "step_forward":"上前", "step_back":"后退", "turn_away":"转身", "bow":"鞠躬"},
		"presence":{"on_stage":"在场", "offscreen":"画外", "exit":"退场"}
	}
	for field in options:
		if line.get("type") == "thought" and field in ["action", "presence"]:
			continue
		for value in options[field]:
			picker.add_item(labels[field] + " · " + options[field][value])
			choices.append({"op":"set_block_field", "field":field, "value":value})
	picker.add_item("留白 · 0.6 秒")
	choices.append({"op":"set_scene_beat", "value":{"kind":"accent", "pause_sec":0.6}})
	picker.add_item("取消留白")
	choices.append({"op":"set_scene_beat", "value":{"kind":"normal"}})
	var save := modal.add_footer_button("保存并刷新", "primary")
	picker.select(-1)
	save.disabled = true
	picker.item_selected.connect(func(_idx: int) -> void: save.disabled = false)
	save.pressed.connect(func() -> void:
		save.disabled = true
		picker.disabled = true
		target.disabled = true
		var selected := targets[target.selected]
		var ref: Dictionary = selected.source_refs[0]
		var change := choices[picker.selected].duplicate(true)
		change["anchor"] = {"segment":ref.segment}
		if change.op == "set_scene_beat" and ref.has("char_start"):
			change.value["at_char"] = int(ref.char_start)
		var error: String = await quick_fix.call(change)
		if is_instance_valid(modal):
			modal.close()
		if not error.is_empty():
			_flash_toast(error)
		elif not _current_page_blocks.is_empty() and _current_page_blocks[0] == line:
			_refresh_fixed_line(loader.load_package(_current_pack_path), ref.segment, _opt_str(selected, "id"), int(ref.get("char_start", -1)))
	)
	modal.open()


func _refresh_fixed_line(updated: Dictionary, segment: String, block_id: String, start: int = -1) -> void:
	var blocks: Array = updated.get("scenes", {}).get(curr_scene_id, {}).get("blocks", [])
	var index := -1
	for i in range(blocks.size()):
		var block: Dictionary = blocks[i]
		if block.get("type") not in ["dialogue", "thought", "narration"]:
			continue
		if start < 0 and block.get("id") == block_id:
			index = i
			break
		for ref in block.get("source_refs", []):
			if ref.get("segment") != segment:
				continue
			if start < 0 or (int(ref.get("char_start", -1)) <= start and start < int(ref.get("char_end", -1))):
				index = i
				break
		if start >= 0 and index >= 0:
			break
	if index < 0 or history_stack.is_empty():
		_flash_toast("已保存，重新进入本场查看修改")
		return
	var entry: Dictionary = history_stack.pop_back()
	if entry.queue_idx < index and entry.exec_queue[entry.queue_idx].get("id") == blocks[entry.queue_idx].get("id") and entry.exec_queue.slice(0, entry.queue_idx) == blocks.slice(0, entry.queue_idx):
		var previous := entry.duplicate()
		previous.exec_queue = blocks
		history_stack.append(previous)
	# Keep a snapshot only if the commands that produced it are unchanged.
	var kept: Array[Dictionary] = []
	for past in history_stack:
		var fresh: Array = updated.scenes.get(past.scene_id, {}).get("blocks", [])
		var end: int = past.queue_idx + 1
		if end <= fresh.size() and past.exec_queue.slice(0, end) == fresh.slice(0, end):
			past.exec_queue = fresh
			kept.append(past)
	history_stack = kept
	pkg = updated
	stage_canvas.bind_package(loader, pkg)
	audio.bind_package(loader, pkg)
	if entry.exec_queue.slice(0, entry.queue_idx) != blocks.slice(0, index):
		stage_canvas.clear_stage(0.0)
		var was_skipping := skip_mode
		skip_mode = true
		for i in range(index):
			var b: Dictionary = blocks[i]
			if b.get("command") in ["background", "show", "hide", "move", "expression", "act"] and (_opt_str(b, "condition").is_empty() or _eval_cond(b.condition)):
				_exec_command(b)
		skip_mode = was_skipping
		entry["stage"] = _capture_stage_with_music()
	entry["exec_queue"] = blocks
	entry["queue_idx"] = index
	_restore_history_entry(entry)
	_flash_toast("已保存并刷新 · " + _opt_str(blocks[index], "text").left(24))


func _toggle_hide_ui() -> void:
	if choice_overlay.visible or _any_modal_open():
		return
	_ui_hidden = not _ui_hidden
	hud_root.visible = not _ui_hidden
	stage_canvas.set_head_bubble_visible(not _ui_hidden)
	location_card.visible = false if _ui_hidden else location_card.visible


func _toggle_backlog() -> void:
	if backlog_overlay.visible:
		backlog_overlay.close()
		return
	BacklogView.render(backlog_list_vbox, backlog_entries, settings_modal.prefs)
	backlog_overlay.open()
	_scroll_backlog_to_bottom.call_deferred()


func _sync_comparison() -> void:
	var label := "舞台" if settings_modal.prefs.reading_track == "faithful" else "原著"
	hud_dock.set_label("compare", "返回" if settings_modal.comparing_text else label)
	hud_dock.set_active("compare", settings_modal.comparing_text)


func _toggle_reading_track(compare := false) -> void:
	if compare:
		settings_modal.toggle_comparison()
		return
	var index := ReadingTracks.MODES.find(settings_modal.prefs.reading_track)
	var target := posmod(index - 1, ReadingTracks.MODES.size())
	settings_modal.set_reading_track(ReadingTracks.MODES[target])
	_flash_toast(ReadingTracks.LABELS[target] + "　V 切换 · Shift+V 对照")


func _toggle_auto() -> void:
	auto_mode = not auto_mode
	hud_dock.set_label("auto", "自动 · 开" if auto_mode else "自动")
	hud_dock.set_active("auto", auto_mode)
	_reset_auto_wait()


func _toggle_skip() -> void:
	skip_mode = not skip_mode
	hud_dock.set_label("skip", "快进 · 开" if skip_mode else "快进")
	hud_dock.set_active("skip", skip_mode)


func _reset_auto_wait() -> void:
	_auto_remaining = clampf(float(settings_modal.prefs.get("auto_delay", 1.6)), 0.5, 5.0)
	if center_narration.visible and _typing_tween == null:
		# 整段淡入也要留出平时逐字显示的阅读时间。
		var cps := float(settings_modal.prefs["chars_per_sec"])
		_auto_remaining += UITheme.dur("slow")
		if cps < VNSettingsModalScript.INSTANT_TEXT_CPS:
			_auto_remaining += plain_body_text.length() / maxf(10.0, cps)


func _capture_stage_image() -> Image:
	if DisplayServer.get_name() == "headless":
		return null
	var vp_tex: ViewportTexture = get_viewport().get_texture()
	return vp_tex.get_image() if vp_tex != null else null


func _open_save_gallery() -> void:
	_cached_stage_thumb = _capture_stage_image()
	save_gallery_modal.open_gallery(_pkg_id(), "save", true)


func _open_load_gallery() -> void:
	save_gallery_modal.open_gallery(_pkg_id(), "load", true)


func _open_flowchart() -> void:
	if flowchart_modal.visible:
		flowchart_modal.close()
		return
	flowchart_modal.open_flowchart(pkg, discovery, curr_scene_id)


func character_name_visible(cid: String) -> bool:
	var state: Dictionary = stage_canvas.stage_state.get(cid, {})
	if state.get("anonymous", false) or state.get("backstage", false):
		return false
	var reveal := _opt_str(pkg.get("characters_by_id", {}).get(cid, {}), "first_named_segment_id")
	if reveal.is_empty():
		return true
	return _past_source(reveal)


func _past_source(reveal: String) -> bool:
	# Discovery persists across rewinds. Limit it to the current reading position.
	var current := queue_idx - 1
	if _waiting_advance and not _current_page_keys.is_empty() and not history_stack.is_empty():
		current = history_stack.back()["queue_idx"]
	for i in range(current, -1, -1):
		for ref in exec_queue[i].get("source_refs", []):
			if ref.get("match") != "exact":
				continue
			var source := _opt_str(ref, "segment")
			if source == reveal:
				return i < current or (queue_idx == exec_queue.size() and _current_page_keys.is_empty() and not _waiting_advance)
			if source.begins_with("p_") and reveal.begins_with("p_"):
				return source.naturalnocasecmp_to(reveal) > 0
	return false


func _open_codex() -> void:
	if codex_modal.visible:
		codex_modal.close()
		return
	codex_modal.open_codex(pkg, loader, discovery, stage_canvas.stage_state, character_name_visible, _past_source)


func _jump_to_checkpoint(cp_key: String) -> void:
	var cp: Dictionary = discovery.get_checkpoint(cp_key)
	if cp.is_empty():
		return
	var sc_id: String = str(cp.get("scene_id", ""))
	var scenes: Dictionary = pkg.get("scenes", {})
	if not scenes.has(sc_id):
		return
	_stage_pause_remaining = 0.0
	_clear_scene_intro()
	curr_scene_id = sc_id
	variables = (cp.get("variables", {}) as Dictionary).duplicate(true)
	history_stack.clear()
	var scene: Dictionary = scenes[sc_id]
	exec_queue = (scene.get("blocks", []) as Array).duplicate(true)
	queue_idx = clampi(int(cp.get("queue_idx", 0)), 0, exec_queue.size())
	var snap: Dictionary = cp.stage_snapshot if cp.get("stage_snapshot") is Dictionary else {}
	_apply_atmosphere_at(scene, exec_queue, queue_idx, snap)
	stage_canvas.restore_snapshot(snap, exec_queue, queue_idx)
	_restore_music(snap, queue_idx)
	_flash_toast("✦ 已穿越至命运分岔点")
	_pump_until_pause()


func _open_mod_manager() -> void:
	if mod_manager_modal.visible:
		mod_manager_modal.close()
		return
	mod_manager_modal.open_manager(pkg, plugin_host)


func _reload_package_with_mods() -> void:
	if _current_pack_path == "":
		return
	var was_title: bool = title_overlay.visible
	var keep_sc: String = "" if was_title else curr_scene_id
	start_package(_current_pack_path, keep_sc, _from_studio, _active_theme_spec, not was_title)
	mod_manager_modal.open_manager(pkg, plugin_host)
	_flash_toast("✦ 模组叠层已重新挂载")


func _open_settings() -> void:
	if settings_modal.has_method("set_navigation_context"):
		settings_modal.set_navigation_context(not title_overlay.visible, _from_studio, host_return_label)
	settings_modal.open()


func _ask_confirm(title_txt: String, desc_txt: String, ok_label: String, on_ok: Callable) -> void:
	if confirm_modal == null:
		on_ok.call()
		return
	confirm_modal.set_title(title_txt, "")
	_confirm_desc_lbl.text = desc_txt
	_confirm_ok_btn.text = ok_label
	_confirm_action = on_ok
	confirm_modal.open()


func _request_return_title() -> void:
	if title_overlay.visible:
		return
	_ask_confirm(
		"返回作品标题",
		"确定要返回作品标题画面吗？尚未保存的当前阅读进度将会丢失。",
		"返回标题",
		func() -> void:
			if settings_modal.visible:
				settings_modal.close()
			_open_title_screen()
	)


func _request_return_host() -> void:
	if title_overlay.visible:
		if settings_modal.visible:
			settings_modal.close()
		_on_exit_pressed()
		return
	_ask_confirm(
		host_return_label,
		"确定要结束当前阅读并" + host_return_label + "吗？尚未保存的阅读进度将会丢失。",
		"确认返回",
		func() -> void:
			if settings_modal.visible:
				settings_modal.close()
			_on_exit_pressed()
	)


func save_to_slot(slot_id: String, thumb: Image = null, silent: bool = false) -> void:
	if pkg.is_empty() or curr_scene_id == "":
		return
	var cur_blk_id: String = ""
	var page_size := _current_page_keys.size() if _waiting_advance else 0
	var block_idx: int = maxi(0, queue_idx - maxi(page_size, 1))
	var stage_snapshot: Dictionary = _capture_stage_with_music()
	if page_size > 0 and not history_stack.is_empty():
		# Saves reopen the page, so replay from the cast as it stood before its first beat.
		block_idx = history_stack.back()["queue_idx"]
		stage_snapshot = history_stack.back()["stage"]
	var between := _stage_pause_remaining > 0.0 and not _waiting_advance
	if between:
		for cid in _routes:
			if _routes[cid].departing:
				stage_snapshot.stage_state.erase(cid)
	if block_idx < exec_queue.size() and typeof(exec_queue[block_idx]) == TYPE_DICTIONARY:
		cur_blk_id = _opt_str(exec_queue[block_idx], "id")
	var payload: Dictionary = SaveSystemScript.build_save_payload(
		_pkg_id(), curr_scene_id, cur_blk_id, block_idx, stage_snapshot
	)
	if between and cur_blk_id != "":
		payload["after_command"] = true
	payload["variables"] = variables.duplicate(true)
	if plugin_host != null:
		payload["addon_states"] = plugin_host.capture_addons_save()
	var sc_dict: Dictionary = pkg.get("scenes", {}).get(curr_scene_id, {})
	# Only a line inside an injected route reaches its return marker before a later choice.
	for i in range(block_idx + 1, exec_queue.size()):
		var following: Dictionary = exec_queue[i]
		if following.has("inline_resume"):
			payload["inline_resume"] = following["inline_resume"]
			break
		if following.get("type") == "choice":
			break
	payload["scene_title"] = _opt_str(sc_dict, "title") if _opt_str(sc_dict, "title") != "" else curr_scene_id
	var excerpt := plain_body_text
	if chapter_card.visible and block_idx < exec_queue.size():
		var opening: Dictionary = exec_queue[block_idx]
		excerpt = _opt_str(opening, "prompt") if opening.get("type") == "choice" else _opt_str(opening, "text")
	payload["excerpt"] = excerpt.substr(0, 42)
	var slim_log: Array = []
	# Restoring will present the saved page and add its original blocks to the log again.
	var log_end := maxi(0, backlog_entries.size() - page_size)
	for i in range(maxi(0, log_end - 25), log_end):
		var line: Dictionary = backlog_entries[i].duplicate()
		line.erase("snapshot")
		slim_log.append(line)
	payload["backlog"] = slim_log
	var use_img: Image = thumb if thumb != null else _capture_stage_image()
	if SaveSystemScript.write_slot(_pkg_id(), slot_id, payload, use_img) and not silent:
		_flash_toast("✦ 存档已保存 (" + slot_id.to_upper() + ")")


func _silent_autosave() -> void:
	save_to_slot("autosave", null, true)


func load_from_slot(slot_id: String) -> bool:
	var data: Dictionary = SaveSystemScript.read_slot(_pkg_id(), slot_id)
	if data.is_empty():
		_flash_toast("暂无该槽位记录")
		return false
	var sc_id: String = str(data.get("scene_id", curr_scene_id))
	_performance.recent.clear()
	var scenes: Dictionary = pkg.get("scenes", {})
	if not scenes.has(sc_id):
		_flash_toast("存档中的场景不可用，请检查作品版本和剧情模组")
		return false
	_stage_pause_remaining = 0.0
	variables = (data.get("variables", {}) as Dictionary).duplicate(true)
	_clear_scene_intro()
	if plugin_host != null and typeof(data.get("addon_states")) == TYPE_DICTIONARY:
		plugin_host.restore_addons_save(data["addon_states"])
	backlog_entries.clear()
	_backlog_offset = 0
	if typeof(data.get("backlog")) == TYPE_ARRAY:
		for item in data["backlog"]:
			if typeof(item) == TYPE_DICTIONARY:
				backlog_entries.append(item)
	history_stack.clear()
	var scene: Dictionary = scenes[sc_id]
	curr_scene_id = sc_id
	exec_queue = (scene.get("blocks", []) as Array).duplicate(true)
	queue_idx = _resume_queue_index(scene, data)
	var snap: Dictionary = data.stage_snapshot if data.get("stage_snapshot") is Dictionary else {}
	_apply_atmosphere_at(scene, exec_queue, queue_idx, snap)
	stage_canvas.restore_snapshot(snap, exec_queue, queue_idx)
	_restore_music(snap, queue_idx)
	_flash_toast("✦ 已读取进度 (" + slot_id.to_upper() + ")")
	_restore_reading_page()
	return true


func _resume_queue_index(scene: Dictionary, data: Dictionary) -> int:
	var resume: Variant = data.get("inline_resume")
	if resume is Dictionary:
		for i in range(exec_queue.size()):
			var choice: Dictionary = exec_queue[i]
			if choice.get("type") != "choice" or choice.get("id") != resume.get("choice_id"):
				continue
			for option in choice.get("options", []):
				var blocks: Array = option.get("blocks", [])
				for j in range(blocks.size()):
					if blocks[j].get("id") == data.get("block_id"):
						_insert_inline_route(option, i + 1, choice.id, resume.get("stage_before", {}))
						return i + 1 + j + int(SaveSystemScript.resume_after(blocks[j], data))
			# If a mod removed the saved branch line, reopen its original choice.
			return i
	return SaveSystemScript.resolve_block_index(scene, data)


func quick_save() -> void:
	save_to_slot("quicksave")


func quick_load() -> void:
	load_from_slot("quicksave")


func _flash_toast(msg: String) -> void:
	var tone: String = "success" if msg.begins_with("✦") else "neutral"
	UIToast.show_on(stage_viewport, msg.trim_prefix("✦ ").trim_prefix("✦"), tone)


func _show_ending_card() -> void:
	stage_canvas.hide_head_bubble()
	_waiting_advance = false
	var entries: Array = [
		{"text": "从头重新品读", "lineage": "canon", "allowed": true, "hint": "", "id": "replay"},
		{"text": "返回作品主标题", "lineage": "canon", "allowed": true, "hint": "", "id": "title"},
	]
	if _from_studio:
		entries.append({"text": host_return_label, "lineage": "derived", "allowed": true, "hint": "", "id": "studio"})
	_pending_choice = {"ending": true, "entries": entries}
	choice_panel.set_prompt("全 篇 终 幕")
	choice_panel.set_options(entries)
	choice_panel.open()
	playback_completed.emit()


func _on_exit_pressed() -> void:
	_clear_scene_intro()
	_finish_typing()
	_restore_stage_fps_limit()
	_commit_current_block_read(true)
	audio.stop_all_audio()
	exit_to_studio_requested.emit()


func set_plugin_status_badge(text_str: String) -> void:
	if status_badge == null:
		return
	status_badge.set_text(text_str)


func spawn_floating_delta(msg: String) -> void:
	if float_layer == null or DisplayServer.get_name() == "headless":
		return
	var pill: PanelContainer = PanelContainer.new()
	pill.mouse_filter = Control.MOUSE_FILTER_IGNORE
	pill.add_theme_stylebox_override("panel", UITheme.style_with("chip.accent", {
		"bg": UITheme.col("bg_elevated"), "pad_h": float(UITheme.space(4)), "pad_v": float(UITheme.space(2)),
		"shadow": UITheme.col("shadow"), "shadow_size": 10.0,
	}))
	var lbl: Label = UITheme.label(msg, "accent", "font_size_base", true)
	pill.add_child(lbl)
	float_layer.add_child(pill)
	pill.reset_size()
	var vp: Vector2 = stage_canvas._vp_size()
	pill.position = Vector2(vp.x - 320.0, 78.0 + float(float_layer.get_child_count() - 1) * 44.0)
	pill.modulate.a = 0.0
	var tw: Tween = create_tween().set_parallel(true)
	tw.tween_property(pill, "modulate:a", 1.0, 0.16)
	tw.tween_property(pill, "position:y", pill.position.y - 28.0, 1.35).set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
	tw.chain().tween_property(pill, "modulate:a", 0.0, 0.30)
	tw.chain().tween_callback(pill.queue_free)


func _notify_var_delta(_vn: String, _val: Variant, _is_add: bool = false) -> void:
	if plugin_host != null:
		plugin_host.notify_variables_changed(variables)


func _exec_set_block(blk: Dictionary) -> void:
	var vn: String = _opt_str(blk, "variable")
	var op_s: String = _opt_str(blk, "op")
	var val: Variant = blk.get("value", 0)
	if vn == "":
		return
	if op_s == "+=" and (typeof(val) == TYPE_INT or typeof(val) == TYPE_FLOAT):
		variables[vn] = float(variables.get(vn, 0)) + float(val)
		_notify_var_delta(vn, val, true)
	elif op_s == "-=" and (typeof(val) == TYPE_INT or typeof(val) == TYPE_FLOAT):
		variables[vn] = float(variables.get(vn, 0)) - float(val)
		_notify_var_delta(vn, -float(val), true)
	else:
		variables[vn] = val
		_notify_var_delta(vn, val, false)


func _apply_set_dict_entry(k: String, val: Variant) -> void:
	if k.ends_with("+"):
		var vn: String = k.substr(0, k.length() - 1)
		variables[vn] = float(variables.get(vn, 0)) + float(val)
		_notify_var_delta(vn, val, true)
	elif k.ends_with("-"):
		var vn2: String = k.substr(0, k.length() - 1)
		variables[vn2] = float(variables.get(vn2, 0)) - float(val)
		_notify_var_delta(vn2, -float(val), true)
	else:
		variables[k] = val
		_notify_var_delta(k, val, false)


func _apply_set_map(m: Dictionary) -> void:
	for rk in m.keys():
		_apply_set_dict_entry(str(rk), m[rk])


func _eval_cond(expr: String) -> bool:
	return Conditions.evaluate(expr, variables)


func clear_plugin_mounts() -> void:
	if choice_panel != null:
		choice_panel.clear_custom_view()
	if hud_dock != null:
		for ch in hud_dock.get_children():
			if ch.has_meta("plugin_btn"):
				ch.queue_free()
	for pm in _plugin_modals:
		if is_instance_valid(pm):
			pm.queue_free()
	_plugin_modals.clear()


func register_plugin_hud_button(_id: String, label_text: String, on_pressed: Callable) -> Button:
	var b: Button = hud_dock.add_extra("plugin:" + _id, label_text, "puzzle")
	b.set_meta("plugin_btn", true)
	b.pressed.connect(on_pressed)
	return b


func mount_plugin_overlay(ctrl: Control) -> void:
	if ctrl == null:
		return
	plugin_overlay_root.add_child(ctrl)
	_plugin_modals.append(ctrl)


func _scroll_backlog_to_bottom() -> void:
	if backlog_scroll == null or not is_instance_valid(backlog_scroll):
		return
	await get_tree().process_frame
	if is_instance_valid(backlog_scroll):
		var vbar: VScrollBar = backlog_scroll.get_v_scroll_bar()
		if vbar != null:
			backlog_scroll.scroll_vertical = int(vbar.max_value)
