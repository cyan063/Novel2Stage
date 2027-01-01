class_name StudioImportDialog
extends UIModal
## 导入与概览共用切分、生成设置。编辑已有作品时只提交改动，不发送原文。

signal submitted(payload: Dictionary)
signal preview_requested(payload: Dictionary, revision: int)

const ReadingTracks = preload("res://scripts/core/reading_tracks.gd")
const ENCODINGS := ["auto", "utf-8", "gb18030"]
const CHAPTER_MODES := ["auto", "single", "custom", "length"]
const POV_HINTS := ["auto", "first_person", "third_person"]
const QUALITY_TIERS := ["balanced", "fast", "fine"]
const SAMPLE_TITLE: String = "风雪夜归录（示例）"
const SAMPLE_TEXT: String = (
	"第一章 断桥客栈\n\n"
	+ "寒雨拍打着破旧的木窗，大堂烛火摇曳不定。\n\n"
	+ "沈青崖按住剑柄低声道：“师姐，今夜渡口已有金刀门暗桩埋伏。”\n\n"
	+ "苏映雪凝眉答道：“无妨，断剑残片既已到手，天亮前必出临安。”\n\n"
	+ "店小二端着热茶走近笑道：“二位客官，风雪太急，且饮杯热茶暖身。”\n\n"
	+ "第二章 古刹寒钟\n\n"
	+ "五更时分，城外寒山古刹钟声悠远，积雪没过石阶。\n\n"
	+ "沈青崖回首望向城楼叹道：“十年血仇，终有一日水落石出。”\n"
)

var mode_tabs: TabContainer
var source_seg: UISegmented
var file_path_edit: LineEdit
var text_edit: TextEdit
var char_count_label: Label
var title_edit: LineEdit
var encoding_opt: OptionButton
var chapter_mode_opt: OptionButton
var custom_regex_edit: LineEdit
var chapter_target: SpinBox
var sentence_max_spin: SpinBox
var pov_opt: OptionButton
var preset_opt: OptionButton
var quality_opt: OptionButton
var adaptation_opt: OptionButton
var lib_dir_edit: LineEdit
var error_label: Label
var file_dialog: FileDialog
var dir_dialog: FileDialog

var _initial: Dictionary = {}
var _other_library_dirs: Array = []
var _copy_required := false
var _preset_ids: Array[String] = []
var _preview_label: Label
var _preview_revision := 0
var _advanced_box: VBoxContainer
var _advanced_btn: UIButton
var _advanced_tween: Tween
var _collapsed_scroll: int
var _fields: Array[UIField] = []
var _regex_field: UIField
var _submit_btn: UIButton
var _cancel_btn: UIButton
var _progress_box: VBoxContainer
var _progress_label: Label
var _progress_bar: UIProgress
var importing: bool = false


func _init(settings: Dictionary = {}) -> void:
	super._init("导入小说", "导入只在本机整理原文。完成后可在概览试玩，或在章节页勾选要生成的章节。", "file-plus", Vector2(940, 820))
	_build_ui()
	if not settings.is_empty():
		_edit_settings(settings)


func _build_ui() -> void:
	# ---------- 来源 ----------
	_body_scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_RESERVE
	# 切换来源后，等正文重新排版再刷新滚动范围。
	body.resized.connect(_body_scroll.queue_sort, CONNECT_DEFERRED)
	source_seg = UISegmented.new([
		{"id": "file", "label": "本地文件", "icon": "file-up"},
		{"id": "text", "label": "粘贴文本", "icon": "clipboard-paste"},
	], 0)
	source_seg.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
	source_seg.selected.connect(func(_id: String, idx: int) -> void: _set_mode(idx))
	body.add_child(source_seg)

	mode_tabs = TabContainer.new()
	mode_tabs.tabs_visible = false
	mode_tabs.custom_minimum_size.y = UITheme.px(145)
	body.add_child(mode_tabs)

	var file_tab: UIPanel = UIPanel.new("inset", {"pad_h": float(UITheme.space(5)), "pad_v": float(UITheme.space(5))})
	var file_col: VBoxContainer = VBoxContainer.new()
	file_col.add_theme_constant_override("separation", UITheme.space(3))
	file_tab.add_child(file_col)
	var file_hint: Label = UITheme.label("支持 TXT、Markdown、EPUB、DOCX 和 HTML。正文会保存在作品中，原文件保持不变。", "text_muted", "font_size_hud")
	file_hint.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	file_col.add_child(file_hint)
	var f_row: HBoxContainer = HBoxContainer.new()
	f_row.add_theme_constant_override("separation", UITheme.space(2))
	file_path_edit = UIField.line("点击右侧浏览，或直接粘贴本地文件路径…")
	f_row.add_child(file_path_edit)
	var browse_btn: UIButton = UIButton.new("浏览文件", "secondary", "folder-open")
	browse_btn.pressed.connect(func() -> void: file_dialog.popup_centered_ratio(0.7))
	f_row.add_child(browse_btn)
	file_col.add_child(f_row)
	var sample_btn: UIButton = UIButton.new("试试示例小说", "link", "sparkles")
	sample_btn.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
	sample_btn.pressed.connect(_load_sample)
	file_col.add_child(sample_btn)
	file_tab.name = "file"
	mode_tabs.add_child(file_tab)

	var text_tab: UIPanel = UIPanel.new("inset", {"pad_h": float(UITheme.space(4)), "pad_v": float(UITheme.space(3))})
	var text_col: VBoxContainer = VBoxContainer.new()
	text_col.add_theme_constant_override("separation", UITheme.space(2))
	text_tab.add_child(text_col)
	var t_bar := HFlowContainer.new()
	char_count_label = UITheme.label("当前字数：0 字", "text_muted", "font_size_hud")
	char_count_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	t_bar.add_child(char_count_label)
	var paste_btn: UIButton = UIButton.new("从剪贴板粘贴", "ghost", "clipboard-paste")
	paste_btn.font_key = "font_size_hud"
	paste_btn.pressed.connect(_on_paste_clipboard)
	t_bar.add_child(paste_btn)
	text_col.add_child(t_bar)
	text_edit = TextEdit.new()
	text_edit.placeholder_text = "在此直接粘贴小说章节或片段正文…"
	text_edit.size_flags_vertical = Control.SIZE_EXPAND_FILL
	text_edit.custom_minimum_size = Vector2(0, UITheme.px(150))
	text_edit.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	text_edit.text_changed.connect(_on_text_changed)
	text_col.add_child(text_edit)
	text_tab.name = "text"
	mode_tabs.add_child(text_tab)

	# ---------- 基础设置 ----------
	title_edit = UIField.line("留空则自动取文件名或首行")
	encoding_opt = OptionButton.new()
	encoding_opt.add_item("自动识别", 0)
	encoding_opt.add_item("UTF-8", 1)
	encoding_opt.add_item("GB18030 / GBK", 2)
	chapter_mode_opt = OptionButton.new()
	chapter_mode_opt.add_item("自动识别章节标题", 0)
	chapter_mode_opt.add_item("整篇作为单章（不拆章）", 1)
	chapter_mode_opt.add_item("自定义章回正则", 2)
	chapter_mode_opt.add_item("按字数分章（保留整段）", 3)

	var basic_grid: GridContainer = GridContainer.new()
	basic_grid.columns = 3
	basic_grid.add_theme_constant_override("h_separation", UITheme.space(4))
	basic_grid.add_theme_constant_override("v_separation", UITheme.space(3))
	body.add_child(basic_grid)
	quality_opt = OptionButton.new()
	quality_opt.add_item("均衡（兼顾速度与细节）", 0)
	quality_opt.add_item("快速（每次分析更多原文）", 1)
	quality_opt.add_item("精细（分小段识别人物）", 2)
	quality_opt.tooltip_text = "档位影响模型每次分析的文本量。快速通常请求更少，精细可能耗时更长、费用更高。"
	adaptation_opt = ReadingTracks.selector()
	_add_field(basic_grid, "作品标题", title_edit)
	if WorkshopPages.work_plan_enabled():
		preset_opt = OptionButton.new()
		set_available_presets([])
		_add_field(basic_grid, "题材预设", preset_opt)
	_add_field(basic_grid, "生成档位", quality_opt)
	_add_field(basic_grid, "舞台文本呈现", adaptation_opt)
	_add_field(basic_grid, "分章方式", chapter_mode_opt)
	var hint := UITheme.label("按章选择生成范围。分章方式决定每章包含哪些内容，生成档位影响每次模型分析的文本量。", "text_muted", "font_size_hud")
	hint.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	body.add_child(hint)

	custom_regex_edit = UIField.line("^第[一二三四五六七八九十百0-9]+[章节回]")
	custom_regex_edit.editable = false
	_regex_field = UIField.new("自定义章回正则", custom_regex_edit)
	_regex_field.visible = false
	_fields.append(_regex_field)
	body.add_child(_regex_field)
	chapter_target = SpinBox.new()
	chapter_target.min_value = 100
	chapter_target.max_value = 100000
	chapter_target.step = 100
	chapter_target.value = 4000
	var length_field := UIField.new("每章目标字数（超长段落单独成章）", chapter_target)
	length_field.hide()
	_fields.append(length_field)
	body.add_child(length_field)
	chapter_mode_opt.item_selected.connect(func(idx: int) -> void:
		custom_regex_edit.editable = (idx == 2)
		_regex_field.visible = (idx == 2)
		length_field.visible = (idx == 3)
		_clear_preview()
	)
	var row := HBoxContainer.new()
	var preview := UIButton.new("预览分章", "secondary", "book-open")
	preview.pressed.connect(_on_submit_pressed.bind(true))
	row.add_child(preview)
	_preview_label = UITheme.label("", "text_muted", "font_size_hud")
	_preview_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_preview_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	row.add_child(_preview_label)
	body.add_child(row)
	file_path_edit.text_changed.connect(_clear_preview)
	encoding_opt.item_selected.connect(_clear_preview)
	custom_regex_edit.text_changed.connect(_clear_preview)
	chapter_target.value_changed.connect(_clear_preview)

	# ---------- 高级 ----------
	_advanced_btn = UIButton.new("高级设置", "ghost", "chevron-down")
	_advanced_btn.toggle_mode = true
	_advanced_btn.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
	_advanced_btn.toggled.connect(_toggle_advanced)
	body.add_child(_advanced_btn)

	_advanced_box = VBoxContainer.new()
	_advanced_box.visible = false
	_advanced_box.modulate.a = 0.0
	_advanced_box.add_theme_constant_override("separation", UITheme.space(3))
	body.add_child(_advanced_box)
	var adv_grid: GridContainer = GridContainer.new()
	adv_grid.columns = 3
	adv_grid.add_theme_constant_override("h_separation", UITheme.space(4))
	adv_grid.add_theme_constant_override("v_separation", UITheme.space(3))
	_advanced_box.add_child(adv_grid)
	_body_scroll.resized.connect(_fit_form_columns.bind(basic_grid, adv_grid))
	sentence_max_spin = SpinBox.new()
	sentence_max_spin.min_value = 20
	sentence_max_spin.max_value = 500
	sentence_max_spin.step = 10
	sentence_max_spin.value = 120
	pov_opt = OptionButton.new()
	pov_opt.add_item("自动判定视角", 0)
	pov_opt.add_item("第一人称（保留“我”叙事位）", 1)
	pov_opt.add_item("第三人称（群像 / 全知视角）", 2)
	_add_field(adv_grid, "单句字数上限", sentence_max_spin)
	_add_field(adv_grid, "叙事视角", pov_opt)
	_add_field(adv_grid, "文本编码", encoding_opt)
	var lib_row: HBoxContainer = HBoxContainer.new()
	lib_row.add_theme_constant_override("separation", UITheme.space(2))
	lib_dir_edit = UIField.line("可选：挂载本地角色立绘 / 背景目录")
	lib_row.add_child(lib_dir_edit)
	var lib_btn: UIButton = UIButton.new("选择", "secondary", "folder")
	lib_btn.pressed.connect(func() -> void: dir_dialog.popup_centered_ratio(0.65))
	lib_row.add_child(lib_btn)
	_advanced_box.add_child(UIField.new("本地素材库", lib_row))

	error_label = UITheme.label("", "danger", "font_size_hud")
	error_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_body_scroll.add_sibling(error_label)
	error_label.visible = false

	# ---------- 页脚 ----------
	_progress_box = VBoxContainer.new()
	_progress_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_progress_box.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	_progress_box.custom_minimum_size.x = UITheme.px(150)
	_progress_box.visible = false
	footer.add_child(_progress_box)
	_progress_label = UITheme.label("", "text_primary", "font_size_hud")
	_progress_label.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_progress_label.mouse_filter = Control.MOUSE_FILTER_PASS
	_progress_box.add_child(_progress_label)
	_progress_bar = UIProgress.new()
	_progress_box.add_child(_progress_bar)
	_cancel_btn = add_footer_button("取消", "ghost")
	_cancel_btn.pressed.connect(close)
	_submit_btn = add_footer_button("导入", "primary", "file-plus")
	_submit_btn.pressed.connect(_on_submit_pressed)

	file_dialog = FileDialog.new()
	file_dialog.file_mode = FileDialog.FILE_MODE_OPEN_FILE
	file_dialog.access = FileDialog.ACCESS_FILESYSTEM
	file_dialog.use_native_dialog = true
	file_dialog.filters = PackedStringArray(["*.txt, *.md, *.markdown, *.epub, *.docx, *.html, *.htm, *.xhtml ; 小说与剧本文件"])
	file_dialog.file_selected.connect(_on_file_picked)
	add_child(file_dialog)

	dir_dialog = FileDialog.new()
	dir_dialog.file_mode = FileDialog.FILE_MODE_OPEN_DIR
	dir_dialog.access = FileDialog.ACCESS_FILESYSTEM
	dir_dialog.use_native_dialog = true
	dir_dialog.dir_selected.connect(func(d: String) -> void: lib_dir_edit.text = d)
	add_child(dir_dialog)
	_refresh_inputs()


func _edit_settings(settings: Dictionary) -> void:
	set_title("作品设置", "生成档位、视角和素材库用于后续生成。舞台文本呈现会同步到现有故事包。")
	card_size.y = 660
	source_seg.hide()
	mode_tabs.hide()
	_preview_label.get_parent().hide()
	title_edit.text = settings.title
	quality_opt.select(maxi(0, QUALITY_TIERS.find(settings.quality_tier)))
	adaptation_opt.select(maxi(0, ReadingTracks.MODES.find(settings.adaptation_mode)))
	pov_opt.select(maxi(0, POV_HINTS.find(settings.pov_hint)))
	encoding_opt.select(maxi(0, ENCODINGS.find(settings.encoding)))
	var mode: int = maxi(0, CHAPTER_MODES.find(settings.chapter_mode))
	chapter_mode_opt.select(mode)
	chapter_mode_opt.item_selected.emit(mode)
	if not settings.custom_chapter_patterns.is_empty():
		custom_regex_edit.text = settings.custom_chapter_patterns[0]
	chapter_target.step = 1
	chapter_target.value = settings.chapter_target_chars
	sentence_max_spin.max_value = 1000
	sentence_max_spin.step = 1
	sentence_max_spin.value = settings.sentence_max_chars
	if not settings.library_dirs.is_empty():
		lib_dir_edit.text = settings.library_dirs[0]
		_other_library_dirs = settings.library_dirs.slice(1)
	_copy_required = settings.copy_required
	_initial = _form_values()
	_submit_btn.text = "保存设置"
	if _copy_required:
		var warning := UITheme.label("已有生成记录或修订。调整分章、单句字数或编码时，将用完整原文新建作品，原作品和已有成果保留在书架。", "warning", "font_size_hud")
		warning.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		body.add_child(warning)
		body.move_child(warning, 2)
		chapter_mode_opt.item_selected.connect(_refresh_save_label)
		custom_regex_edit.text_changed.connect(_refresh_save_label)
		chapter_target.value_changed.connect(_refresh_save_label)
		sentence_max_spin.value_changed.connect(_refresh_save_label)
		encoding_opt.item_selected.connect(_refresh_save_label)


func _refresh_save_label(_change: Variant) -> void:
	_submit_btn.text = "新建作品" if build_payload().has("create_copy") else "保存设置"


func _add_field(grid: GridContainer, label_txt: String, ctrl: Control) -> void:
	var field: UIField = UIField.new(label_txt, ctrl)
	_fields.append(field)
	grid.add_child(field)


func refresh_theme() -> void:
	super.refresh_theme()
	_refresh_inputs()


func _refresh_inputs() -> void:
	if body == null:
		return
	for ctrl in [title_edit, encoding_opt, chapter_mode_opt, custom_regex_edit, chapter_target, sentence_max_spin, pov_opt,
			preset_opt, quality_opt, adaptation_opt, lib_dir_edit, file_path_edit, text_edit]:
		if ctrl != null:
			UIInputStyle.apply(ctrl)
		if ctrl is OptionButton:
			ctrl.fit_to_longest_item = false
			ctrl.clip_text = true


func _set_mode(idx: int) -> void:
	mode_tabs.current_tab = idx
	_clear_preview()
	mode_tabs.custom_minimum_size.y = UITheme.px(250 if idx == 1 else 145)
	if source_seg != null and source_seg.current_index != idx:
		source_seg.select(idx, false)


func _fit_form_columns(basic_grid: GridContainer, advanced_grid: GridContainer) -> void:
	var columns: int = clampi(floori(_body_scroll.size.x / UITheme.px(270)), 1, 3)
	basic_grid.columns = columns
	advanced_grid.columns = columns


func _toggle_advanced(expand: bool = not _advanced_btn.button_pressed) -> void:
	_advanced_btn.set_pressed_no_signal(expand)
	_advanced_btn.icon_name = "chevron-up" if expand else "chevron-down"
	if _advanced_tween != null:
		_advanced_tween.kill()
	if not _advanced_box.visible:
		_collapsed_scroll = _body_scroll.scroll_vertical
	_advanced_box.show()
	var target := _collapsed_scroll
	if expand:
		var bottom := _advanced_btn.get_rect().end.y + body.get_theme_constant("separation") + _advanced_box.get_combined_minimum_size().y
		target = int(clampf(bottom - _body_scroll.size.y, 0.0, _advanced_btn.position.y))
	var duration := UITheme.dur("normal")
	if duration <= 0.0 or not is_inside_tree():
		_advanced_box.visible = expand
		_advanced_box.modulate.a = float(expand)
		if is_inside_tree():
			await get_tree().process_frame
			if _advanced_btn.button_pressed == expand:
				_body_scroll.scroll_vertical = target
		return
	_advanced_tween = create_tween().set_parallel().set_trans(Tween.TRANS_CUBIC).set_ease(UITheme.ease_type())
	_advanced_tween.tween_property(_advanced_box, "modulate:a", float(expand), duration)
	_advanced_tween.tween_property(_body_scroll, "scroll_vertical", target, duration)
	if not expand:
		_advanced_tween.chain().tween_callback(_advanced_box.hide)


func _load_sample() -> void:
	_set_mode(1)
	text_edit.text = SAMPLE_TEXT
	title_edit.text = SAMPLE_TITLE
	_on_text_changed()


func _on_text_changed() -> void:
	char_count_label.text = "原文 %d 字符 · %d 处引号" % [text_edit.text.length(), text_edit.text.count("“")]
	_clear_preview()


func _clear_preview(_change: Variant = null) -> void:
	_preview_revision += 1
	_preview_label.text = ""
	if not is_visible_in_tree() or mode_tabs.current_tab != 1 or text_edit.text.strip_edges().is_empty():
		return
	var revision := _preview_revision
	await get_tree().create_timer(0.4).timeout
	if revision == _preview_revision and is_visible_in_tree():
		_on_submit_pressed(true)


func show_preview(result: Dictionary, revision: int) -> void:
	if revision != _preview_revision or importing:
		return
	if result.get("_status") != 200:
		_preview_label.text = str(result.get("error", "无法预览分章"))
		return
	_preview_label.text = "共 %d 章 · %d 字 · 首章 %d 字" % [result.total_chapters, result.total_chars, result.first_chars]
	if result.total_chapters == 1:
		_preview_label.text += "（包含全文）"


func set_available_presets(presets: Array) -> void:
	if preset_opt == null:
		return
	preset_opt.clear()
	_preset_ids.clear()
	preset_opt.add_item("自定义（不套用预设）")
	_preset_ids.append("")
	for p in presets:
		if typeof(p) == TYPE_DICTIONARY and bool(p.get("valid", false)):
			var pid: String = str(p.get("id", ""))
			preset_opt.add_item(str(p.get("name", pid)))
			_preset_ids.append(pid)
	UIInputStyle.apply(preset_opt)


func set_error(message: String) -> void:
	error_label.text = message
	error_label.visible = not message.is_empty()


func open_modal() -> void:
	if importing:
		return
	set_error("")
	open()


func close() -> void:
	if not importing:
		super.close()


func set_importing(active: bool) -> void:
	importing = active
	_submit_btn.disabled = active
	_cancel_btn.disabled = active
	_close_btn.disabled = active
	_progress_box.visible = active
	_progress_bar.indeterminate = active
	if active:
		set_error("")
		update_import_progress("正在提交导入任务" if _initial.is_empty() else "正在保存设置", 0.0, true, 0.0)


func update_import_progress(stage: String, progress: float, indeterminate: bool, elapsed: float) -> void:
	_progress_label.text = "%s · 已用时 %.0f 秒" % [stage, elapsed]
	_progress_label.tooltip_text = _progress_label.text
	_progress_bar.indeterminate = indeterminate
	_progress_bar.value = progress


func _on_file_picked(p: String) -> void:
	file_path_edit.text = p
	if title_edit.text.strip_edges() == "":
		title_edit.text = p.get_file().get_basename()
	_on_submit_pressed(true)


func _on_paste_clipboard() -> void:
	text_edit.text = DisplayServer.clipboard_get()
	_on_text_changed()


func _form_values() -> Dictionary:
	var payload: Dictionary = {
		"encoding": ENCODINGS[maxi(0, encoding_opt.selected)],
		"chapter_mode": CHAPTER_MODES[maxi(0, chapter_mode_opt.selected)],
		"sentence_max_chars": int(sentence_max_spin.value),
		"pov_hint": POV_HINTS[maxi(0, pov_opt.selected)],
		"quality_tier": QUALITY_TIERS[maxi(0, quality_opt.selected)],
		"adaptation_mode": ReadingTracks.MODES[maxi(0, adaptation_opt.selected)],
		"library_dirs": _other_library_dirs.duplicate(),
	}
	if not lib_dir_edit.text.strip_edges().is_empty():
		payload.library_dirs.push_front(lib_dir_edit.text.strip_edges())
	if title_edit.text.strip_edges() != "":
		payload["title"] = title_edit.text.strip_edges()
	if payload["chapter_mode"] == "custom":
		payload["custom_chapter_patterns"] = [custom_regex_edit.text.strip_edges()]
	elif payload["chapter_mode"] == "length":
		payload["chapter_target_chars"] = int(chapter_target.value)
	if preset_opt != null and preset_opt.selected > 0 and preset_opt.selected < _preset_ids.size():
		var chosen_preset: String = _preset_ids[preset_opt.selected]
		if chosen_preset != "":
			payload["genre_preset"] = chosen_preset
	return payload


func build_payload() -> Dictionary:
	var payload := _form_values()
	if not _initial.is_empty():
		for key in payload.keys():
			if payload[key] == _initial.get(key):
				payload.erase(key)
			elif _copy_required and key in ["chapter_mode", "custom_chapter_patterns", "chapter_target_chars", "sentence_max_chars", "encoding"]:
				payload["create_copy"] = true
		return payload
	if mode_tabs.current_tab == 0:
		payload["source_path"] = file_path_edit.text.strip_edges()
	else:
		payload["text_content"] = text_edit.text
	return payload


func _on_submit_pressed(preview := false) -> void:
	if importing:
		return
	var payload: Dictionary = build_payload()
	if not _initial.is_empty() and title_edit.text.strip_edges().is_empty():
		set_error("请填写作品标题。")
		return
	if _initial.is_empty() and mode_tabs.current_tab == 0 and str(payload.get("source_path", "")) == "":
		set_error("请先选择本地小说文件，或切换到「粘贴文本」。")
		return
	if _initial.is_empty() and mode_tabs.current_tab == 1 and str(payload.get("text_content", "")).strip_edges() == "":
		set_error("请先粘贴小说正文内容，或点击「试试示例小说」。")
		return
	if chapter_mode_opt.selected == 2 and custom_regex_edit.text.strip_edges() == "":
		set_error("已选择自定义章回，请填写章回标题正则。")
		return
	set_error("")
	_preview_revision += 1
	if preview:
		_preview_label.text = "正在本机识别章节…"
		preview_requested.emit(payload, _preview_revision)
	else:
		_preview_label.text = ""
		submitted.emit(payload)
