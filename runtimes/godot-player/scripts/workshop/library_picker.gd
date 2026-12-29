extends UIModal

signal page_requested(query: String, offset: int)
signal preview_requested(item: Dictionary, revision: int)
signal apply_requested(item: Dictionary)

const LibraryView = preload("res://scripts/workshop/library_view.gd")
const LoadingView = preload("res://scripts/ui/ui_workshop_loading.gd")
const ImageViewer = preload("res://scripts/studio/portrait_case_viewer.gd")
const EXPRESSION_CN = preload("res://scripts/workshop/assets_page.gd").EXPRESSION_CN
const LABEL_NAMES := {
	"character": "角色", "variant": "造型", "outfit": "服装", "expression": "表情", "action": "动作",
	"location": "地点", "time_of_day": "时段", "weather": "天气", "bank_id": "系列", "tag": "匹配标签",
}

var scope: Dictionary
var browsing: bool
var revision: int = 0
var _rows: Array = []
var _selected: Dictionary = {}
var _offset: int = 0
var _total: int = 0
var _query: LineEdit
var _load_view := LoadingView.new("folder-open", LoadingView.Layout.MEDIA_LIST)
var _progress := LoadingView.inline_progress()
var _list: ItemList
var _count: Label
var _detail: UIPanel
var _name: Label
var _tags: HFlowContainer
var _status: Label
var _previous: UIButton
var _next: UIButton
var _apply: UIButton
var _texture: TextureRect
var _zoom: UIButton
var _player: AudioStreamPlayer
var _controls: HBoxContainer
var _play: UIButton
var _seek: UISlider
var _time: Label
var _busy: bool = false


func _init(target: Dictionary) -> void:
	browsing = target.has("library") or target.has("tag")
	super("素材预览" if browsing else "从素材库选用", str(target.get("title", "")), "folder-open", Vector2(1080, 740), true)
	scope = target.duplicate()
	var search: HBoxContainer = HBoxContainer.new()
	search.add_theme_constant_override("separation", UITheme.space(2))
	body.add_child(search)
	_query = UIField.line("搜索角色或台词" if choosing_line() else "搜索文件名或标签，多个词用空格分隔")
	_query.clear_button_enabled = true
	UIInputStyle.apply(_query)
	if scope.get("kind") == "bgm":
		_query.placeholder_text = "搜索曲名或标签，如「钢琴 慢速」"
	elif scope.get("kind") == "sfx":
		_query.placeholder_text = "搜索音效，如「拔剑」「敲门」「落钱」"
	elif scope.get("kind") == "portrait":
		_query.placeholder_text = "搜索人物或标签，如「古风 书生」"
	search.add_child(_query)
	_query.text_submitted.connect(func(_text: String) -> void: _request_page(0))
	_query.text_changed.connect(func(value: String) -> void:
		if value.is_empty():
			_request_page(0)
	)
	var find: UIButton = UIButton.new("搜索", "secondary", "search")
	find.pressed.connect(func() -> void: _request_page(0))
	search.add_child(find)
	var content: HBoxContainer = HBoxContainer.new()
	content.size_flags_vertical = Control.SIZE_EXPAND_FILL
	content.add_theme_constant_override("separation", UITheme.space(3))
	body.add_child(content)
	_load_view.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	content.add_child(_load_view)
	_list = ItemList.new()
	_list.custom_minimum_size.y = UITheme.px(165)
	_list.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_list.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_list.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_list.add_theme_font_override("font", UITheme.font())
	_list.add_theme_font_size_override("font_size", UITheme.fsize("font_size_base"))
	_list.add_theme_constant_override("v_separation", UITheme.space(3))
	_list.item_selected.connect(_select_row)
	content.add_child(_list)
	_detail = UIPanel.new("inset")
	_detail.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_detail.size_flags_stretch_ratio = 1.5
	content.add_child(_detail)
	var column := VBoxContainer.new()
	column.alignment = BoxContainer.ALIGNMENT_CENTER
	column.add_theme_constant_override("separation", UITheme.space(3))
	_detail.add_child(column)
	var heading := HBoxContainer.new()
	column.add_child(heading)
	_name = UITheme.label("", "text_primary", "font_size_base", true)
	_name.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_name.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	heading.add_child(_name)
	heading.add_child(_progress)
	_zoom = UIButton.new("查看大图", "secondary", "maximize")
	_zoom.pressed.connect(_open_image)
	heading.add_child(_zoom)
	_texture = TextureRect.new()
	_texture.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_texture.custom_minimum_size.y = UITheme.px(128)
	_texture.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	_texture.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	column.add_child(_texture)
	_tags = HFlowContainer.new()
	_tags.add_theme_constant_override("h_separation", UITheme.space(2))
	_tags.add_theme_constant_override("v_separation", UITheme.space(2))
	column.add_child(_tags)
	_build_audio(column)
	_status = UITheme.label("", "text_muted", "font_size_hud")
	_status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	body.add_child(_status)
	_count = UITheme.label("", "text_muted", "font_size_hud")
	_count.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_count.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	footer.add_child(_count)
	_previous = add_footer_button("上一页")
	_previous.pressed.connect(func() -> void: _request_page(maxi(0, _offset - 50)))
	_next = add_footer_button("下一页")
	_next.pressed.connect(func() -> void: _request_page(_offset + 50))
	if not browsing:
		_apply = add_footer_button("为这句选择录音" if choosing_line() else "应用到作品", "primary")
		_apply.pressed.connect(func() -> void: apply_requested.emit(_selected))
	closed.connect(func() -> void:
		_clear_preview()
		queue_free()
	)


func _build_audio(column: VBoxContainer) -> void:
	_player = AudioStreamPlayer.new()
	add_child(_player)
	_player.finished.connect(_stop_audio)
	_controls = HBoxContainer.new()
	_controls.add_theme_constant_override("separation", UITheme.space(2))
	column.add_child(_controls)
	_play = UIButton.new("试听", "primary", "play")
	_play.pressed.connect(_toggle_audio)
	_controls.add_child(_play)
	_seek = UISlider.new()
	_seek.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_seek.accessibility_name = "试听进度"
	_seek.value_changed.connect(func(pos: float) -> void:
		if _player.playing:
			_player.seek(pos)
		_update_time(pos)
	)
	_controls.add_child(_seek)
	_time = UITheme.label("", "text_muted", "font_size_hud")
	_controls.add_child(_time)
	var stop := UIButton.new("停止", "ghost", "square")
	stop.pressed.connect(_stop_audio)
	_controls.add_child(stop)


func _toggle_audio() -> void:
	if _player.playing:
		_player.stop()
		_play.text = "继续"
		_play.icon_name = "play"
	else:
		_player.play(_seek.value)
		_play.text = "暂停"
		_play.icon_name = "pause"


func _stop_audio() -> void:
	_player.stop()
	_seek.set_value_no_signal(0.0)
	_update_time(0.0)
	_play.text = "试听"
	_play.icon_name = "play"


func _process(_delta: float) -> void:
	if _player.playing:
		var pos := _player.get_playback_position()
		_seek.set_value_no_signal(pos)
		_update_time(pos)


func _update_time(pos: float) -> void:
	var length := _seek.max_value
	if length < 10.0:
		_time.text = "%.2f / %.2f 秒" % [pos, length]
	else:
		_time.text = "%d:%02d / %d:%02d" % [pos / 60, int(pos) % 60, length / 60, int(length) % 60]


func _open_image() -> void:
	var viewer := ImageViewer.new()
	add_child(viewer)
	viewer.restore_focus_on_close(_zoom)
	viewer.closed.connect(viewer.queue_free)
	viewer.open_image(_name.text, _texture.texture, "panel")


func choosing_line() -> bool:
	return str(scope.get("kind", "")) == "voice" and not scope.has("target")


func _clear_preview() -> void:
	revision += 1
	_progress.hide()
	_stop_audio()
	_player.stream = null
	_texture.texture = null
	_detail.hide()
	_texture.hide()
	_zoom.hide()
	_controls.hide()
	if _apply:
		_apply.disabled = true


func _request_page(offset: int) -> void:
	if _busy:
		return
	_clear_preview()
	_offset = offset
	_rows = []
	_list.clear()
	_list.hide()
	_selected = {}
	_count.text = ""
	_previous.disabled = true
	_next.disabled = true
	_load_view.set_message("正在加载台词…" if choosing_line() else "正在加载素材…", true)
	_status.hide()
	page_requested.emit(_query.text.strip_edges(), offset)


func start() -> void:
	open()
	_request_page(0)


func _item_name(row: Dictionary) -> String:
	var labels: Dictionary = row.get("labels", {})
	var title := str(row.file).get_file()
	var tags: Array = labels.get("tags", [])
	var kind: String = LibraryView.ASSET_NAMES.get(row.asset_kind, "待分类")
	if row.asset_kind == "portrait" and labels.has("character"):
		var expr: String = labels.get("expression", "neutral")
		title = "%s · %s" % [labels.character, EXPRESSION_CN.get(expr, expr)]
	elif row.asset_kind in ["sfx", "background"] and not tags.is_empty():
		title = "%s · %s" % [tags[0], title]
	elif row.asset_kind == "bgm":
		for tag in tags:
			if str(tag).begins_with("曲名:"):
				title = str(tag).trim_prefix("曲名:")
	return "%s  ·  %s" % [kind, title]


func _item_tags(row: Dictionary) -> PackedStringArray:
	var labels: Dictionary = row.labels
	var fields := PackedStringArray()
	for key in LABEL_NAMES:
		if labels.has(key):
			fields.append("%s  %s" % [LABEL_NAMES[key], labels[key]])
	var values := labels.values()
	for tag in row.get("browse_tags", labels.get("tags", [])):
		if tag not in values and tag not in fields:
			fields.append(tag)
	return fields


func set_page(data: Dictionary) -> void:
	_load_view.set_message("")
	_list.show()
	_status.show()
	_rows = data.get("items", [])
	_total = int(data.get("total", 0))
	_previous.disabled = _offset == 0
	_next.disabled = _offset + 50 >= _total
	if int(data.get("_status", 0)) != 200:
		_status.text = str(data.get("error", "读取失败"))
		return
	for row in _rows:
		if choosing_line():
			_list.add_item("%s  %s%s" % [row.get("speaker", ""), row.get("text", ""), "  [已配音]" if row.get("assigned", false) else ""])
		else:
			var title := _item_name(row)
			if scope.has("tag"):
				title += "  ·  " + str(scope.libraries[row.library])
			elif not browsing:
				title += "  ·  " + str(row.library_name)
			var index := _list.add_item(title)
			_list.set_item_tooltip(index, title + "\n" + " · ".join(_item_tags(row)) + "\n" + str(row.file))
	if _rows.is_empty():
		_status.text = "没有找到匹配的台词" if choosing_line() else "没有找到匹配的素材"
		if scope.has("library") and _query.text.is_empty():
			_status.text = "这个包中没有可预览的图片或音频。"
		return
	_count.text = "%d–%d  /  共 %d 项" % [_offset + 1, _offset + _rows.size(), _total]
	if browsing:
		_list.select(0)
		_select_row(0)
	else:
		_status.text = "请选择一句台词" if choosing_line() else "选择素材即可预览"


func _select_row(index: int) -> void:
	if _busy:
		return
	_clear_preview()
	_selected = _rows[index]
	if choosing_line():
		_apply.disabled = false
		_status.text = str(_selected.get("text", ""))
		return
	_name.text = _item_name(_selected)
	for child in _tags.get_children():
		child.queue_free()
	var tags := _item_tags(_selected)
	if tags.is_empty():
		_tags.add_child(UITheme.label("暂无标签", "text_muted", "font_size_hud"))
	for tag in tags:
		_tags.add_child(UIChip.new(tag, "accent" if tag.begins_with("匹配标签") else "neutral"))
	_detail.show()
	_progress.show()
	_status.text = "正在读取…"
	preview_requested.emit(_selected, revision)


func set_preview(texture: Texture2D, audio: AudioStream) -> void:
	_progress.hide()
	_status.text = "%s  ·  %s  ·  %s" % [_selected.file, String.humanize_size(int(_selected.size)), _selected.license]
	if scope.has("tag"):
		_status.text = str(scope.libraries[_selected.library]) + "  ·  " + _status.text
	if scope.get("kind") == "portrait":
		_status.text += " · 会替换当前定妆照及库中配套的表情"
	if _selected.license == "unknown":
		_status.text += " · 授权待核实，无法直接公开发布"
	if texture != null:
		_texture.texture = texture
		_texture.show()
		_zoom.show()
		_status.text += "  ·  %d × %d" % [texture.get_width(), texture.get_height()]
	elif audio != null:
		_player.stream = audio
		_seek.max_value = audio.get_length()
		_update_time(0.0)
		_controls.show()
		if not browsing:
			_toggle_audio()
	else:
		_status.text += " · 预览读取失败，请检查文件或刷新素材库"
		return
	if _apply:
		_apply.disabled = false


func show_apply_status(message: String, busy: bool) -> void:
	_busy = busy
	_progress.visible = busy
	_status.text = message
	_apply.disabled = busy
	_list.mouse_filter = Control.MOUSE_FILTER_IGNORE if busy else Control.MOUSE_FILTER_STOP
