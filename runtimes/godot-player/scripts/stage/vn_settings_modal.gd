class_name VNSettingsModal
extends UIModal
## 《葬花/三伏》美学风格设置中心（左侧竖向书签导航 + 右侧分组卡片 + 分段式开关 + 底部循环滚动台词预览窗）。

signal prefs_changed(prefs: Dictionary, changed_key: String)
signal return_title_requested()
signal return_host_requested()

const PREFS_PATH: String = "user://vn_player_prefs.json"
const FPS_LIMITS: Array[int] = [0, 60, 120]
const TITLE_CARD_MODES: Array[String] = ["off", "chapter", "scene"]
const DENSITIES := ["restrained", "standard", "rich"]
const ReadingTracks = preload("res://scripts/core/reading_tracks.gd")
const DEFAULT_TEXT_CPS := 45.0
const INSTANT_TEXT_CPS: float = 115.0

const PREVIEW_LINES: Array[Dictionary] = [
	{"speaker": "苏映雪", "text": "“寒江风雪虽急，但既得《断剑残卷》铁证，今夜定能与诸位同破此局。”"},
	{"speaker": "沈舟", "text": "“前路纵有千重暗流，只要这盏孤灯不灭，真相终会浮出水面！”"},
	{"speaker": "苏映雪 · 心声", "text": "（指尖微凉……原来他早已在《旧日盟约》的夹页里留了后手。）"},
]

var prefs: Dictionary = {
	"fullscreen": false,
	"stage_aspect": "fill",
	"fps_limit": 0,
	"title_cards": "off",
	"stage_density": "standard",
	"background_transitions": true,
	"ui_scale": 1.0,
	"dialogue_font_family": "",
	"dialogue_font_color": "",
	"dialogue_height": UIDialogue.DEFAULT_HEIGHT_RATIO,
	"dialogue_opacity": 0.91,
	"reading_track": "stage_condensed",
	"line_spacing": 6,
	"chars_per_sec": DEFAULT_TEXT_CPS,
	"auto_delay": 1.6,
	"skip_unread": false,
	"tint_read_text": true,
	"rich_text_fx": true,
	"speaker_motion_enabled": false,
	"head_bubble_motion": true,
	"master_vol": 1.0,
	"bgm_vol": 0.80,
	"ambient_vol": 0.65,
	"sfx_vol": 0.85,
	"voice_vol": 0.95,
	"interjections": false,
	"type_sfx": false,
	"reduce_effects": false,
	"plugin_prefs": {},
}

var _nav_vbox: VBoxContainer
var _nav_buttons: Array[Button] = []
var _pages: Array[Control] = []
var _cur_page_idx: int = 0
var _reset_btn: UIButton
var _to_title_btn: UIButton
var _to_host_btn: UIButton

var _preview_box: PanelContainer
var _preview_name_lbl: Label
var _preview_status_lbl: Label
var _preview_rtl: RichTextLabel

var _preview_line_idx: int = 0
var _preview_char_pos: float = 0.0
var _preview_total_chars: int = 30
var _preview_wait_timer: float = 0.0
var _preview_waiting: bool = false

var _save_dirty: bool = false
var _save_debounce: float = 0.0
var _slider_refs: Dictionary = {}
var _slider_lbls: Dictionary = {}
var _toggle_refs: Dictionary = {}
var _aspect_seg: UISegmented = null
var _fps_limit_seg: UISegmented
var _title_cards_seg: UISegmented
var _density_seg: UISegmented
var _reading_track_seg: UISegmented
var _saved_track := ""
var comparing_text := false
var _package_track := "stage_condensed"
var _studio_sfx_seg: UISegmented
var _game_sfx_seg: UISegmented
var _dialogue_font_options: UIFontSettings

var _plugin_vbox: VBoxContainer
var _plugin_schemas: Array[Dictionary] = []
var _audio_ref: Node = null


func _init() -> void:
	super._init("环境与演出设定", "界面、文本演播、声音与扩展参数", "settings", Vector2(1080, 820))
	_load_prefs_disk()
	_build_ui()


func open() -> void:
	_sync_audio_toggles()
	if DisplayServer.get_name() != "headless":
		var is_fs: bool = DisplayServer.window_get_mode() == DisplayServer.WINDOW_MODE_FULLSCREEN
		prefs["fullscreen"] = is_fs
		if _toggle_refs.has("fullscreen") and is_instance_valid(_toggle_refs["fullscreen"]):
			(_toggle_refs["fullscreen"] as UISegmented).select(0 if is_fs else 1, false)
	_restart_preview_roll(false)
	super.open()


func close() -> void:
	if _save_dirty:
		save_prefs_disk()
		_save_dirty = false
	super.close()


func _process(delta: float) -> void:
	if _save_dirty:
		_save_debounce -= delta
		if _save_debounce <= 0.0:
			_save_dirty = false
			save_prefs_disk()
	if not is_visible_in_tree() or _preview_rtl == null:
		return
	_step_preview_roll(delta)


func _step_preview_roll(delta: float) -> void:
	var cps: float = float(prefs.get("chars_per_sec", 45.0))
	var delay_sec: float = clampf(float(prefs.get("auto_delay", 1.6)), 0.4, 5.0)
	if not _preview_waiting:
		if cps < INSTANT_TEXT_CPS:
			_preview_char_pos += delta * maxf(10.0, cps)
			var shown: int = mini(floori(_preview_char_pos), _preview_total_chars)
			if shown != _preview_rtl.visible_characters:
				_preview_rtl.visible_characters = shown
				if _cur_page_idx == 1 and _audio_ref != null and _audio_ref.has_method("play_type_tick"):
					_audio_ref.call("play_type_tick")
			if shown < _preview_total_chars:
				return
		_preview_waiting = true
		_preview_wait_timer = delay_sec
	else:
		_preview_wait_timer -= delta
		if _preview_status_lbl != null:
			var mode_tag: String = "· 瞬间呈现" if cps >= INSTANT_TEXT_CPS else "· 句间停顿"
			_preview_status_lbl.text = "%s · %.1fs 后下一句" % [mode_tag, maxf(0.0, _preview_wait_timer)]
		if _preview_wait_timer <= 0.0:
			_restart_preview_roll(true)


func _restart_preview_roll(advance_line: bool = false) -> void:
	if advance_line:
		_preview_line_idx = (_preview_line_idx + 1) % PREVIEW_LINES.size()
	_preview_char_pos = 0.0
	_preview_waiting = false
	_preview_wait_timer = 0.0
	_refresh_preview_text()
	var cps: float = float(prefs.get("chars_per_sec", 45.0))
	if _preview_rtl != null:
		_preview_rtl.visible_characters = -1 if cps >= INSTANT_TEXT_CPS else 0
	if _preview_status_lbl != null:
		_preview_status_lbl.text = "瞬间呈现" if cps >= INSTANT_TEXT_CPS else "▶ 实时滚动演播 · %d字/秒" % roundi(cps)


func _load_prefs_disk() -> void:
	if not FileAccess.file_exists(PREFS_PATH):
		return
	var fa: FileAccess = FileAccess.open(PREFS_PATH, FileAccess.READ)
	if fa == null:
		return
	var d: Variant = JSON.parse_string(fa.get_as_text())
	fa.close()
	if typeof(d) == TYPE_DICTIONARY:
		for k in prefs.keys():
			if d.has(k):
				prefs[k] = d[k]
	prefs["dialogue_font_family"] = UITheme.valid_font_family(prefs["dialogue_font_family"])
	prefs["dialogue_font_color"] = UITheme.valid_font_color(prefs["dialogue_font_color"])
	var height: Variant = prefs["dialogue_height"]
	prefs["dialogue_height"] = (
		clampf(height, UIDialogue.MIN_HEIGHT_RATIO, UIDialogue.MAX_HEIGHT_RATIO)
		if typeof(height) in [TYPE_INT, TYPE_FLOAT] else UIDialogue.DEFAULT_HEIGHT_RATIO
	)
	prefs["fps_limit"] = normalize_fps_limit(prefs["fps_limit"])
	if prefs["title_cards"] not in TITLE_CARD_MODES:
		prefs["title_cards"] = "off"
	if prefs["stage_density"] not in DENSITIES:
		prefs["stage_density"] = "standard"
	if d is Dictionary and d.get("reading_track") is String and d.reading_track in ReadingTracks.MODES + ["verbatim"]:
		_saved_track = ReadingTracks.normalize(d.reading_track)
	prefs.reading_track = _saved_track if _saved_track else _package_track


static func normalize_fps_limit(value: Variant) -> int:
	if typeof(value) == TYPE_INT or typeof(value) == TYPE_FLOAT:
		var limit: int = int(value)
		if limit in FPS_LIMITS and value == limit:
			return limit
	return 0


func save_prefs_disk() -> void:
	var fa: FileAccess = FileAccess.open(PREFS_PATH, FileAccess.WRITE)
	if fa != null:
		fa.store_string(JSON.stringify(prefs.merged({"reading_track": _saved_track}, true), "	"))
		fa.close()


func bind_audio(a: Node) -> void:
	_audio_ref = a


func register_plugin_settings(addon_id: String, section_title: String, items: Array) -> void:
	for i in range(_plugin_schemas.size()):
		if str(_plugin_schemas[i].get("addon_id", "")) == addon_id:
			_plugin_schemas.remove_at(i)
			break
	_plugin_schemas.append({"addon_id": addon_id, "title": section_title, "items": items})
	_rebuild_plugin_settings_page()


func _build_ui() -> void:
	_reset_btn = add_footer_button("恢复默认", "ghost", "rotate-ccw")
	_reset_btn.font_key = "font_size_hud"
	_reset_btn.pressed.connect(_reset_defaults)
	footer.alignment = FlowContainer.ALIGNMENT_BEGIN
	var f_spacer: Control = Control.new()
	f_spacer.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	footer.add_child(f_spacer)
	_to_title_btn = add_footer_button("返回作品标题", "secondary", "home")
	_to_title_btn.font_key = "font_size_hud"
	_to_title_btn.pressed.connect(func() -> void: return_title_requested.emit())
	_to_host_btn = add_footer_button("返回主界面", "secondary", "arrow-left")
	_to_host_btn.font_key = "font_size_hud"
	_to_host_btn.pressed.connect(func() -> void: return_host_requested.emit())
	footer.resized.connect(func() -> void:
		f_spacer.visible = footer.size.x >= UITheme.px(540)
	)

	var body_h: HBoxContainer = HBoxContainer.new()
	body_h.size_flags_vertical = Control.SIZE_EXPAND_FILL
	body_h.add_theme_constant_override("separation", UITheme.space(5))
	body.add_child(body_h)

	_nav_vbox = VBoxContainer.new()
	_nav_vbox.custom_minimum_size = Vector2(UITheme.px(200), 0)
	_nav_vbox.add_theme_constant_override("separation", UITheme.space(1.5))
	body_h.add_child(_nav_vbox)

	var pages_wrap: Control = Control.new()
	pages_wrap.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	pages_wrap.size_flags_vertical = Control.SIZE_EXPAND_FILL
	pages_wrap.custom_minimum_size.x = UITheme.px(160)
	body_h.add_child(pages_wrap)

	var nav_defs: Array = [
		{"label": "画面与排版", "icon": "monitor"},
		{"label": "文本与演播", "icon": "type"},
		{"label": "声音与配音", "icon": "volume-2"},
		{"label": "模组自定义", "icon": "puzzle"},
	]
	for i in range(nav_defs.size()):
		var idx: int = i
		var nb: Button = Button.new()
		nb.text = str(nav_defs[idx]["label"])
		nb.set_meta("icon_name", str(nav_defs[idx]["icon"]))
		nb.alignment = HORIZONTAL_ALIGNMENT_LEFT
		nb.custom_minimum_size = Vector2(0, UITheme.px(46))
		nb.focus_mode = Control.FOCUS_ALL
		nb.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		nb.pressed.connect(func() -> void:
			_switch_page(idx)
		)
		_nav_vbox.add_child(nb)
		_nav_buttons.append(nb)

	_pages.append(_build_display_page(pages_wrap))
	_pages.append(_build_text_page(pages_wrap))
	_pages.append(_build_audio_page(pages_wrap))
	_pages.append(_build_plugin_page(pages_wrap))

	_preview_box = PanelContainer.new()
	_preview_box.custom_minimum_size = Vector2(0, UITheme.px(122))
	body.add_child(_preview_box)
	var pv_v: VBoxContainer = VBoxContainer.new()
	pv_v.add_theme_constant_override("separation", UITheme.space(1.5))
	_preview_box.add_child(pv_v)
	var pv_top: HBoxContainer = HBoxContainer.new()
	pv_v.add_child(pv_top)
	_preview_name_lbl = Label.new()
	_preview_name_lbl.text = "苏映雪"
	_preview_name_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	pv_top.add_child(_preview_name_lbl)
	_preview_status_lbl = Label.new()
	_preview_status_lbl.text = "▶ 实时滚动演播"
	_preview_status_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	pv_top.add_child(_preview_status_lbl)

	_preview_rtl = RichTextLabel.new()
	_preview_rtl.bbcode_enabled = true
	_preview_rtl.visible_characters_behavior = TextServer.VC_CHARS_AFTER_SHAPING
	_preview_rtl.fit_content = true
	_preview_rtl.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_preview_rtl.scroll_active = false
	_preview_rtl.add_theme_stylebox_override("normal", StyleBoxEmpty.new())
	pv_v.add_child(_preview_rtl)

	_switch_page(0)
	refresh_theme_styles()
	_restart_preview_roll(false)


func _switch_page(idx: int) -> void:
	_cur_page_idx = clampi(idx, 0, _pages.size() - 1)
	for i in range(_pages.size()):
		_pages[i].visible = (i == _cur_page_idx)
	_style_nav()


func _style_nav() -> void:
	for i in range(_nav_buttons.size()):
		var nb: Button = _nav_buttons[i]
		var sel: bool = (i == _cur_page_idx)
		var extra: Dictionary = {"bw_left": 4 if sel else 0, "border": UITheme.col("accent"),
			"bg": UITheme.col("accent", 0.16) if sel else Color(0, 0, 0, 0),
			"border_width": 0.0, "pad_h": float(UITheme.space(4)), "pad_v": float(UITheme.space(2))}
		var hover: Dictionary = extra.duplicate()
		hover["bg"] = UITheme.col("text_primary", 0.08) if not sel else UITheme.col("accent", 0.22)
		nb.add_theme_stylebox_override("normal", UITheme.style_with("panel.plain", extra))
		nb.add_theme_stylebox_override("hover", UITheme.style_with("panel.plain", hover))
		nb.add_theme_stylebox_override("pressed", UITheme.style_with("panel.plain", hover))
		nb.add_theme_stylebox_override("focus", UITheme.style("focus"))
		var c: Color = UITheme.col("accent") if sel else UITheme.col("text_muted")
		nb.add_theme_color_override("font_color", c)
		nb.add_theme_color_override("font_hover_color", UITheme.col("text_primary"))
		nb.add_theme_font_override("font", UITheme.font("body", sel))
		nb.add_theme_font_size_override("font_size", UITheme.fsize())
		nb.icon = UITheme.icon(str(nb.get_meta("icon_name", "")), c)
		nb.add_theme_constant_override("icon_max_width", UITheme.px(UITheme.num("icon_size")))
		nb.add_theme_constant_override("h_separation", UITheme.space(2))


func refresh_theme_styles() -> void:
	if _preview_box == null:
		return
	_style_nav()
	_update_live_preview("theme")


func refresh_theme() -> void:
	super.refresh_theme()
	refresh_theme_styles()


func _refresh_preview_text() -> void:
	if _preview_rtl == null:
		return
	var entry: Dictionary = PREVIEW_LINES[_preview_line_idx % PREVIEW_LINES.size()]
	var spk_str: String = str(entry.get("speaker", "苏映雪"))
	var raw_txt: String = str(entry.get("text", ""))
	if _preview_name_lbl != null:
		_preview_name_lbl.text = spk_str
	var btype: String = "thought" if spk_str.find("心声") != -1 else "dialogue"
	_preview_rtl.text = VNStyle.format_dramatic_bbcode(
		raw_txt, btype, "serious", "normal", bool(prefs["rich_text_fx"]), prefs["dialogue_font_color"] == ""
	)
	_preview_total_chars = _preview_rtl.get_total_character_count()


func _update_live_preview(changed_key: String = "") -> void:
	if _preview_box == null:
		return
	var r_scale: float = clampf(float(prefs.get("ui_scale", 1.0)), 0.80, 1.40)
	var op: float = clampf(float(prefs.get("dialogue_opacity", 0.91)), 0.45, 1.0)
	if changed_key in ["", "theme", "dialogue_opacity", "reset"]:
		var base_bg: Color = UITheme.col("dialogue_bg")
		base_bg.a = op
		_preview_box.add_theme_stylebox_override("panel", UITheme.style_with("dialogue", {
			"bg": base_bg, "pad_h": 24.0, "pad_v": 14.0,
		}))
	var family: String = prefs["dialogue_font_family"]
	var color: String = prefs["dialogue_font_color"]
	var base_name_fs: int = maxi(13, roundi(UITheme.reading_fsize("font_size_name") * r_scale))
	var base_body_fs: int = maxi(14, roundi(UITheme.reading_fsize("font_size_dialogue") * r_scale))
	_preview_name_lbl.add_theme_font_override("font", UITheme.reading_font("name", true, family))
	_preview_name_lbl.add_theme_font_size_override("font_size", base_name_fs)
	_preview_name_lbl.add_theme_color_override("font_color", Color.from_string(color, UITheme.col("accent")))
	if _preview_status_lbl != null:
		_preview_status_lbl.add_theme_font_override("font", UITheme.font("body"))
		_preview_status_lbl.add_theme_font_size_override("font_size", UITheme.fsize("font_size_hud"))
		_preview_status_lbl.add_theme_color_override("font_color", UITheme.col("text_muted"))
	_preview_rtl.add_theme_font_override("normal_font", UITheme.reading_font("body", false, family))
	_preview_rtl.add_theme_font_override("bold_font", UITheme.reading_font("body", true, family))
	_preview_rtl.add_theme_font_size_override("normal_font_size", base_body_fs)
	_preview_rtl.add_theme_font_size_override("bold_font_size", base_body_fs)
	_preview_rtl.add_theme_color_override("default_color", UITheme.dialogue_text_color(color))
	_preview_rtl.add_theme_constant_override("line_separation", int(prefs.get("line_spacing", 6)))
	if changed_key in ["", "theme", "rich_text_fx", "dialogue_font", "reset"]:
		_refresh_preview_text()
	if changed_key in ["chars_per_sec", "auto_delay", "rich_text_fx"]:
		_restart_preview_roll(false)


static func _make_page_scroll(parent: Control) -> VBoxContainer:
	var sc: ScrollContainer = ScrollContainer.new()
	sc.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	sc.follow_focus = true
	parent.add_child(sc)
	var vb: VBoxContainer = VBoxContainer.new()
	vb.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	vb.add_theme_constant_override("separation", 8)
	sc.add_child(vb)
	return vb


func _build_display_page(parent: Control) -> Control:
	var vb: VBoxContainer = _make_page_scroll(parent)
	_add_slider_card(vb, "对话框高度", "按画面高度调整，至少保留两行正文。",
		UIDialogue.MIN_HEIGHT_RATIO, UIDialogue.MAX_HEIGHT_RATIO, 0.01, "dialogue_height")
	_add_slider_card(vb, "对话框不透明度", "调低后能透过对话框看到更多画面。", 0.55, 0.98, 0.03, "dialogue_opacity")
	_add_aspect_card(vb)
	_add_toggle_card(vb, "窗口显示模式", "切换窗口化或无边框全屏沉浸阅读（与主窗口实时同步）", "fullscreen", "全屏沉浸", "窗口模式")
	_add_fps_limit_card(vb)
	var row := _make_setting_row_card(vb, "过场标题卡", "关闭时，原文章名随旁白阅读。章首与幕首重合时只显示一次标题。")
	_title_cards_seg = UISegmented.new(["关闭", "仅章节", "章节与幕"], TITLE_CARD_MODES.find(prefs["title_cards"]))
	_title_cards_seg.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	_title_cards_seg.selected.connect(func(_id: String, idx: int) -> void:
		prefs["title_cards"] = TITLE_CARD_MODES[idx]
		_emit_and_save("title_cards")
	)
	row.add_child(_title_cards_seg)
	var density_row := _make_setting_row_card(vb, "舞台演出密度", "克制突出强情绪，标准减少连续重复，丰富保留全部气泡、动作和音效。下句生效。")
	_density_seg = UISegmented.new(["克制", "标准", "丰富"], DENSITIES.find(prefs.stage_density))
	_density_seg.selected.connect(func(_id: String, idx: int) -> void:
		prefs.stage_density = DENSITIES[idx]
		_emit_and_save("stage_density")
	)
	density_row.add_child(_density_seg)
	_add_toggle_card(vb, "背景转场", "更换背景时播放剧本指定的淡入、叠化或拉幕。关闭后直接切换。", "background_transitions")
	_add_toggle_card(vb, "说话人动效", "说话人立绘轻微放大，镜头平缓地横向跟随。", "speaker_motion_enabled")
	_add_toggle_card(vb, "头顶情绪动效", "循环播放头顶气泡里的情绪符号。关闭后保留静态气泡。", "head_bubble_motion")
	_add_toggle_card(vb, "护眼与光敏保护", "柔和化强光闪烁、雷电与屏幕震动幅度", "reduce_effects", "护眼柔和", "标准演出")
	return vb.get_parent()


func _add_aspect_card(parent: VBoxContainer) -> void:
	var hb: HBoxContainer = _make_setting_row_card(
		parent, "舞台画幅适配", "在 16:10 / 21:9 屏幕下可延展背景消除黑边，立绘保持 16:9 黄金构图"
	)
	var is_fill: bool = str(prefs.get("stage_aspect", "fill")) != "16_9"
	_aspect_seg = UISegmented.new(["延展铺满", "16:9 画框"], 0 if is_fill else 1)
	_aspect_seg.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	_aspect_seg.selected.connect(func(_id: String, idx: int) -> void:
		prefs["stage_aspect"] = "fill" if idx == 0 else "16_9"
		_emit_and_save("stage_aspect")
	)
	hb.add_child(_aspect_seg)


func _add_fps_limit_card(parent: VBoxContainer) -> void:
	var row: HBoxContainer = _make_setting_row_card(
		parent, "游玩帧率上限", "控制整个游玩画面的刷新上限，包括立绘、镜头和界面动效。"
	)
	_fps_limit_seg = UISegmented.new(
		["跟随显示器", "60 FPS", "120 FPS"], FPS_LIMITS.find(prefs["fps_limit"])
	)
	_fps_limit_seg.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	_fps_limit_seg.selected.connect(func(_id: String, idx: int) -> void:
		prefs["fps_limit"] = FPS_LIMITS[idx]
		_emit_and_save("fps_limit")
	)
	row.add_child(_fps_limit_seg)


func set_package_track(mode: Variant) -> void:
	_package_track = ReadingTracks.normalize(mode)
	comparing_text = false
	_show_reading_track(_saved_track if _saved_track else _package_track)


func _show_reading_track(mode: String) -> void:
	prefs.reading_track = mode
	if _reading_track_seg != null and is_instance_valid(_reading_track_seg):
		_reading_track_seg.select(ReadingTracks.MODES.find(prefs.reading_track), false)


func toggle_comparison() -> void:
	if comparing_text:
		set_package_track(_package_track)
	else:
		comparing_text = true
		_show_reading_track("stage_condensed" if prefs.reading_track == "faithful" else "faithful")
	prefs_changed.emit(prefs, "reading_track")


func set_reading_track(mode: String) -> void:
	_saved_track = ReadingTracks.normalize(mode)
	set_package_track(_package_track)
	_emit_and_save("reading_track")


func _build_text_page(parent: Control) -> Control:
	var vb: VBoxContainer = _make_page_scroll(parent)
	var track_row: HBoxContainer = _make_setting_row_card(
		vb,
		"阅读模式 · V 切换",
		"凝练保留叙述，精简用表演和幕间提示代替部分旁白。Shift+V 对照原著，再按返回。"
	)
	_reading_track_seg = UISegmented.new(
		ReadingTracks.LABELS,
		maxi(0, ReadingTracks.MODES.find(prefs.reading_track))
	)
	_reading_track_seg.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	_reading_track_seg.selected.connect(func(_id: String, idx: int) -> void:
		set_reading_track(ReadingTracks.MODES[idx])
	)
	track_row.add_child(_reading_track_seg)
	_dialogue_font_options = UIFontSettings.new(true)
	_dialogue_font_options.set_values(float(prefs["ui_scale"]), prefs["dialogue_font_family"], prefs["dialogue_font_color"])
	_dialogue_font_options.preferences_changed.connect(func(font_scale: float, family: String, color: String) -> void:
		prefs["ui_scale"] = font_scale
		prefs["dialogue_font_family"] = family
		prefs["dialogue_font_color"] = color
		_emit_and_save("dialogue_font")
	)
	_make_setting_row_card(vb, "对白字体", "应用于对白、旁白、姓名牌和剧情回看。", _dialogue_font_options)
	_add_slider_card(vb, "文字浮现打字速度", "调节台词逐字浮现速率（调至最高即为瞬间整句呈现，见下方动态预览）", 18.0, 120.0, 2.0, "chars_per_sec")
	_add_slider_card(vb, "自动阅读句间停顿", "开启 AUTO 自动演播后，每句读完后的呼吸停顿秒数", 0.6, 3.6, 0.2, "auto_delay")
	_add_slider_card(vb, "台词段落行间距", "调节多行长句之间的垂直呼吸间距", 2.0, 16.0, 1.0, "line_spacing")
	_add_toggle_card(vb, "已读文本区分着色", "重读或回跳至已读过的台词时，自动切换为柔和琥珀已读色调", "tint_read_text", "区分着色", "统一原色")
	_add_toggle_card(vb, "句内动态富文本演出", "短促喊声轻震、心声着色与书名高亮", "rich_text_fx", "动态富文本", "纯色静态")
	_add_toggle_card(vb, "快进 (SKIP) 范围策略", "控制快进模式是否允许跳过尚未阅读过的全新台词", "skip_unread", "全部可快进", "仅快进已读")
	return vb.get_parent()


func _build_audio_page(parent: Control) -> Control:
	var vb: VBoxContainer = _make_page_scroll(parent)
	var studio_row: HBoxContainer = _make_setting_row_card(vb, "游戏外操作音效", "主界面和创作工坊的点击与悬停提示音，与主界面设置同步")
	_studio_sfx_seg = UISegmented.new(["开启", "关闭"])
	_studio_sfx_seg.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	_studio_sfx_seg.selected.connect(func(_id: String, idx: int) -> void:
		UITheme.set_interaction_sfx_preferences(idx == 0, UITheme.game_interaction_sfx_enabled)
		_sync_audio_toggles()
	)
	studio_row.add_child(_studio_sfx_seg)
	var game_row: HBoxContainer = _make_setting_row_card(vb, "游戏内操作音效", "作品标题、游戏内菜单和剧情选项的点击与悬停提示音")
	_game_sfx_seg = UISegmented.new(["开启", "关闭"])
	_game_sfx_seg.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	_game_sfx_seg.selected.connect(func(_id: String, idx: int) -> void:
		UITheme.set_interaction_sfx_preferences(UITheme.studio_interaction_sfx_enabled, idx == 0)
		_sync_audio_toggles()
	)
	game_row.add_child(_game_sfx_seg)
	_sync_audio_toggles()
	_add_slider_card(vb, "游戏主音量 (Master)", "调节游戏内所有声道的总音量", 0.0, 1.0, 0.05, "master_vol")
	_add_slider_card(vb, "角色语音音量 (Voice / CV)", "控制外挂配音 Mod 与实时 TTS 朗读声道音量", 0.0, 1.0, 0.05, "voice_vol")
	_add_toggle_card(vb, "离线语气声", "没有配音时，在强情绪对白中播放短促的合成语气声。", "interjections")
	_add_slider_card(vb, "背景配乐音量 (BGM)", "控制场景主题音乐与氛围配乐音量", 0.0, 1.0, 0.05, "bgm_vol")
	_add_slider_card(vb, "环境声场音量 (Ambient)", "控制风雨、寒雪、夜虫等自然声场循环音量", 0.0, 1.0, 0.05, "ambient_vol")
	_add_slider_card(vb, "界面与演出音效 (SFX)", "控制按键、转场泛音与刀剑碰撞音效音量", 0.0, 1.0, 0.05, "sfx_vol")
	_add_toggle_card(vb, "纸墨打字机轻响", "文字逐字浮现时伴随轻柔的纸墨节拍声", "type_sfx", "开启伴音", "静音浮现")
	return vb.get_parent()


func _sync_audio_toggles() -> void:
	_studio_sfx_seg.select(0 if UITheme.studio_interaction_sfx_enabled else 1)
	_game_sfx_seg.select(0 if UITheme.game_interaction_sfx_enabled else 1)


func _build_plugin_page(parent: Control) -> Control:
	_plugin_vbox = _make_page_scroll(parent)
	_rebuild_plugin_settings_page()
	return _plugin_vbox.get_parent()


func _rebuild_plugin_settings_page() -> void:
	if _plugin_vbox == null:
		return
	for ch in _plugin_vbox.get_children():
		ch.queue_free()
	if _plugin_schemas.is_empty():
		_plugin_vbox.add_child(UIEmptyState.new("puzzle", "没有可配置的插件", "已加载的插件如果注册了设置项，会显示在这里。"))
		return
	var pmap: Dictionary = prefs.get("plugin_prefs", {}) if typeof(prefs.get("plugin_prefs")) == TYPE_DICTIONARY else {}
	for sec in _plugin_schemas:
		var aid: String = str(sec.get("addon_id", ""))
		var stitle: String = str(sec.get("title", aid))
		for item in sec.get("items", []):
			if typeof(item) != TYPE_DICTIONARY:
				continue
			var ikey: String = aid + "." + str(item.get("key", ""))
			var ilabel: String = "【%s】 %s" % [stitle, str(item.get("label", ikey))]
			var idesc: String = str(item.get("desc", "由外部扩展模块注册的自定义参数"))
			if not pmap.has(ikey):
				pmap[ikey] = item.get("default", true)
			if str(item.get("type", "bool")) == "bool":
				_add_plugin_toggle_card(_plugin_vbox, ilabel, idesc, ikey, pmap)
			else:
				_add_plugin_slider_card(
					_plugin_vbox, ilabel, idesc,
					float(item.get("min", 0.5)), float(item.get("max", 2.0)), float(item.get("step", 0.25)),
					ikey, pmap
				)
	prefs["plugin_prefs"] = pmap


func _make_setting_row_card(parent: VBoxContainer, title_txt: String, sub_txt: String,
		content: Control = null) -> HBoxContainer:
	var card: UIPanel = UIPanel.new("card", {"pad_h": float(UITheme.space(5)), "pad_v": float(UITheme.space(3))})
	var hb: HBoxContainer = HBoxContainer.new()
	hb.add_theme_constant_override("separation", UITheme.space(5))
	card.add_child(hb)
	var lv: VBoxContainer = VBoxContainer.new()
	lv.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	lv.add_theme_constant_override("separation", 2)
	var title: Label = UITheme.label(title_txt, "text_primary", "font_size_base", true)
	title.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	lv.add_child(title)
	var sl: Label = UITheme.label(sub_txt, "text_muted", "font_size_hud")
	sl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	lv.add_child(sl)
	if content != null:
		lv.add_child(content)
	hb.add_child(lv)
	parent.add_child(card)
	return hb


func _add_toggle_card(
	parent: VBoxContainer, title_txt: String, sub_txt: String,
	key: String, on_label: String = "开启", off_label: String = "关闭"
) -> void:
	var hb: HBoxContainer = _make_setting_row_card(parent, title_txt, sub_txt)
	var seg: UISegmented = UISegmented.new([on_label, off_label], 0 if bool(prefs.get(key, false)) else 1)
	seg.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	seg.selected.connect(func(_id: String, idx: int) -> void:
		prefs[key] = (idx == 0)
		_emit_and_save(key)
	)
	_toggle_refs[key] = seg
	hb.add_child(seg)


func _add_slider_card(
	parent: VBoxContainer, title_txt: String, sub_txt: String,
	min_v: float, max_v: float, step_v: float, key: String
) -> void:
	var hb: HBoxContainer = _make_setting_row_card(parent, title_txt, sub_txt)
	var ctrl_h: HBoxContainer = HBoxContainer.new()
	ctrl_h.custom_minimum_size = Vector2(UITheme.px(280), 0)
	ctrl_h.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	ctrl_h.add_theme_constant_override("separation", UITheme.space(3))
	var cur_v: float = float(prefs.get(key, min_v))
	var sl: UISlider = UISlider.new(min_v, max_v, step_v, cur_v)
	sl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	var val_lbl: Label = UITheme.label(_fmt_val(key, cur_v), "accent", "font_size_base", true)
	val_lbl.custom_minimum_size = Vector2(UITheme.px(72), 0)
	val_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	sl.value_changed.connect(func(nv: float) -> void:
		prefs[key] = nv
		val_lbl.text = _fmt_val(key, nv)
		_emit_and_save(key)
	)
	_slider_refs[key] = sl
	_slider_lbls[key] = val_lbl
	ctrl_h.add_child(sl)
	ctrl_h.add_child(val_lbl)
	hb.add_child(ctrl_h)


func _add_plugin_toggle_card(
	parent: VBoxContainer, title_txt: String, sub_txt: String, ikey: String, pmap: Dictionary
) -> void:
	var hb: HBoxContainer = _make_setting_row_card(parent, title_txt, sub_txt)
	var tog: UIToggle = UIToggle.new(bool(pmap.get(ikey, true)))
	tog.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	tog.toggled.connect(func(on: bool) -> void:
		pmap[ikey] = on
		prefs["plugin_prefs"] = pmap
		_emit_and_save("plugin:" + ikey)
	)
	hb.add_child(tog)


func _add_plugin_slider_card(
	parent: VBoxContainer, title_txt: String, sub_txt: String,
	min_v: float, max_v: float, step_v: float, ikey: String, pmap: Dictionary
) -> void:
	var hb: HBoxContainer = _make_setting_row_card(parent, title_txt, sub_txt)
	var ctrl_h: HBoxContainer = HBoxContainer.new()
	ctrl_h.custom_minimum_size = Vector2(UITheme.px(260), 0)
	ctrl_h.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	ctrl_h.add_theme_constant_override("separation", UITheme.space(3))
	var cur_v: float = float(pmap.get(ikey, 1.0))
	var sl: UISlider = UISlider.new(min_v, max_v, step_v, cur_v)
	sl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	var vl: Label = UITheme.label("%.2fx" % cur_v, "accent", "font_size_base", true)
	vl.custom_minimum_size = Vector2(UITheme.px(60), 0)
	vl.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	sl.value_changed.connect(func(nv: float) -> void:
		pmap[ikey] = nv
		prefs["plugin_prefs"] = pmap
		vl.text = "%.2fx" % nv
		_emit_and_save("plugin:" + ikey)
	)
	ctrl_h.add_child(sl)
	ctrl_h.add_child(vl)
	hb.add_child(ctrl_h)


static func _fmt_val(key: String, v: float) -> String:
	if key == "chars_per_sec":
		return "瞬间" if v >= INSTANT_TEXT_CPS else ("%d字/s" % int(v))
	if key == "auto_delay":
		return "%.1fs" % v
	if key == "line_spacing":
		return "%d px" % int(v)
	return "%d%%" % int(round(v * 100.0))


func _reset_defaults() -> void:
	UITheme.set_interaction_sfx_preferences(true, true)
	_sync_audio_toggles()
	prefs["stage_aspect"] = "fill"
	prefs.stage_density = "standard"
	prefs["fps_limit"] = 0
	prefs["title_cards"] = "off"
	prefs["background_transitions"] = true
	prefs["ui_scale"] = 1.0
	prefs["dialogue_font_family"] = ""
	prefs["dialogue_font_color"] = ""
	_dialogue_font_options.set_values(1.0, "", "")
	prefs["dialogue_height"] = UIDialogue.DEFAULT_HEIGHT_RATIO
	prefs["dialogue_opacity"] = 0.91
	_saved_track = ""
	set_package_track(_package_track)
	prefs["line_spacing"] = 6
	prefs["chars_per_sec"] = DEFAULT_TEXT_CPS
	prefs["type_sfx"] = false
	prefs["interjections"] = false
	prefs["auto_delay"] = 1.6
	prefs["tint_read_text"] = true
	prefs["skip_unread"] = false
	prefs["rich_text_fx"] = true
	prefs["speaker_motion_enabled"] = false
	prefs["head_bubble_motion"] = true
	for k in _slider_refs.keys():
		var sl: UISlider = _slider_refs[k]
		if is_instance_valid(sl) and prefs.has(k):
			sl.set_value_no_signal(float(prefs[k]))
			if _slider_lbls.has(k) and is_instance_valid(_slider_lbls[k]):
				(_slider_lbls[k] as Label).text = _fmt_val(k, float(prefs[k]))
	for k in _toggle_refs.keys():
		if k == "fullscreen":
			continue
		var sg: UISegmented = _toggle_refs[k]
		if is_instance_valid(sg) and prefs.has(k):
			sg.select(0 if bool(prefs[k]) else 1, false)
	if _aspect_seg != null and is_instance_valid(_aspect_seg):
		_aspect_seg.select(0, false)
	_fps_limit_seg.select(0, false)
	_title_cards_seg.select(0, false)
	_density_seg.select(1, false)
	_emit_and_save("reset")


func _emit_and_save(changed_key: String = "") -> void:
	_save_dirty = true
	_save_debounce = 0.25
	_update_live_preview(changed_key)
	prefs_changed.emit(prefs, changed_key)


func set_navigation_context(in_gameplay: bool, from_studio: bool, host_label: String) -> void:
	if _to_title_btn != null:
		_to_title_btn.visible = in_gameplay
	if _to_host_btn != null:
		_to_host_btn.visible = from_studio
		_to_host_btn.text = host_label
