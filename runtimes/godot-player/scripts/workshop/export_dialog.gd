extends UIModal
## 平台选择与本地导出。仅组合发布时将 Windows 下载包放入网页目录。

signal submitted(targets: Array[String], directory: String, rights: String)

const RIGHTS := ["", "original", "authorized", "declared"]
var _purpose := OptionButton.new()
var _confirm := CheckBox.new()
var _options: Dictionary = {}
var _directory := LineEdit.new()
var _browse := UIButton.new("浏览", "secondary", "folder-open")
var _notice: Label
var _submit: UIButton
var _cancel: UIButton
var _busy := false
var _result := ""


func _init(work_title: String, windows_available: bool, destination: String) -> void:
	super._init("发布游戏", work_title, "rocket", Vector2(620, 704))
	body.add_theme_constant_override("separation", UITheme.space(2))
	_purpose.accessibility_name = "导出用途与原著授权"
	for caption in ["个人试玩 · 不对外分发", "公开发行 · 我的原创作品", "公开发行 · 已获改编与分发授权", "公开发行 · 使用工程声明的原著许可"]:
		_purpose.add_item(caption)
	UIInputStyle.apply(_purpose)
	body.add_child(_purpose)
	_confirm.text = "确认拥有正文、原文回看、封面、主题和素材的分发权"
	UIInputStyle.apply(_confirm)
	body.add_child(_confirm)
	_purpose.item_selected.connect(func(_index: int) -> void:
		_confirm.set_pressed_no_signal(false)
		_update()
	)
	_confirm.toggled.connect(func(_on: bool) -> void: _update())
	body.add_child(UITheme.label("选择发布内容（可多选）", "text_primary", "font_size_base", true))
	_add_option("windows", "Windows 桌面版", "monitor",
		"包含播放器和故事包，可在 Windows 上直接运行。" if windows_available else "未找到 Windows 播放器，请检查本地播放器路径。",
		windows_available, not windows_available)
	_add_option("web", "网页版", "external-link", "生成作品页和播放器，文件只保存在本机。", true)
	_add_option("storypack", "独立故事包", "package", "单独保存 game.storypack，供已有播放器的用户载入。", false)

	body.add_child(UITheme.label("导出到", "text_primary", "font_size_base", true))
	var row := HBoxContainer.new()
	row.add_theme_constant_override("separation", UITheme.space(2))
	body.add_child(row)
	_directory.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_directory.text = destination
	_directory.placeholder_text = "选择一个文件夹"
	_directory.text_changed.connect(func(_text: String) -> void: _update())
	UIInputStyle.apply(_directory)
	row.add_child(_directory)
	row.add_child(_browse)
	var picker := FileDialog.new()
	picker.file_mode = FileDialog.FILE_MODE_OPEN_DIR
	picker.access = FileDialog.ACCESS_FILESYSTEM
	picker.use_native_dialog = true
	picker.dir_selected.connect(func(path: String) -> void:
		_directory.text = path
		_update()
	)
	add_child(picker)
	_browse.pressed.connect(func() -> void:
		if DirAccess.dir_exists_absolute(_directory.text):
			picker.current_dir = _directory.text
		picker.popup_centered_ratio(0.65)
	)
	_notice = _description("")
	body.add_child(_notice)
	_cancel = add_footer_button("取消", "ghost")
	_cancel.pressed.connect(close)
	_submit = add_footer_button("开始导出", "primary", "download")
	_submit.pressed.connect(_on_submit)
	_update()


func _description(message: String) -> Label:
	var label := UITheme.label(message, "text_muted", "font_size_hud")
	label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	return label


func _add_option(key: String, caption: String, icon: String, detail: String, checked: bool, unavailable: bool = false) -> void:
	var panel := UIPanel.new("card", {"pad_h": UITheme.space(3), "pad_v": UITheme.space(2)})
	body.add_child(panel)
	var row := HBoxContainer.new()
	row.add_theme_constant_override("separation", UITheme.space(3))
	panel.add_child(row)
	row.add_child(UIIcon.new(icon, "muted" if unavailable else "accent", 22))
	var col := VBoxContainer.new()
	col.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	row.add_child(col)
	col.add_child(UITheme.label(caption, "text_muted" if unavailable else "text_primary", "font_size_base", true))
	col.add_child(_description(detail))
	var check := CheckBox.new()
	check.accessibility_name = caption
	check.disabled = unavailable
	check.button_pressed = checked
	UIInputStyle.apply(check)
	check.toggled.connect(func(_on: bool) -> void: _update())
	row.add_child(check)
	_options[key] = check
	panel.mouse_default_cursor_shape = Control.CURSOR_ARROW if unavailable else Control.CURSOR_POINTING_HAND
	panel.gui_input.connect(func(event: InputEvent) -> void:
		if event is InputEventMouseButton and event.button_index == MOUSE_BUTTON_LEFT and event.pressed and not check.disabled:
			check.button_pressed = not check.button_pressed
	)


func _targets() -> Array[String]:
	var selected: Array[String] = []
	for key in _options:
		if _options[key].button_pressed:
			selected.append(key)
	return selected


func _update() -> void:
	var selected := _targets()
	var publish := _purpose.selected > 0
	_confirm.visible = publish
	_submit.text = "校验并导出" if publish else "导出试玩版"
	_directory.tooltip_text = _directory.text
	_submit.disabled = selected.is_empty() or not _directory.text.strip_edges().is_absolute_path()
	if selected.is_empty():
		_notice.text = "请至少选择一项发布内容。"
	elif _submit.disabled:
		_notice.text = "请选择文件夹或输入完整路径。"
	elif publish and not _confirm.button_pressed:
		_submit.disabled = true
		_notice.text = "请核对授权。导出包含已生成章节的原文回看，未确认的素材会阻止发行。"
	else:
		_notice.text = "将校验公开发行许可，保留已有版本。" if publish else "仅供个人试玩，未执行公开发行许可校验。"
		if "web" in selected and "windows" in selected:
			_notice.text += " 网页将附带 Windows 下载包。"


func _on_submit() -> void:
	if _busy or _submit.disabled:
		return
	if _result != "":
		OS.shell_open(_result)
		return
	_busy = true
	_cancel.disabled = true
	_close_btn.disabled = true
	_submit.disabled = true
	_submit.text = "正在导出…"
	body.mouse_behavior_recursive = Control.MOUSE_BEHAVIOR_DISABLED
	body.focus_behavior_recursive = Control.FOCUS_BEHAVIOR_DISABLED
	_directory.release_focus()
	_notice.text = "正在校验故事包并整理素材，请稍候。"
	submitted.emit(_targets(), _directory.text.strip_edges(), RIGHTS[_purpose.selected])


func finish(response: Dictionary) -> void:
	_busy = false
	_cancel.disabled = false
	_close_btn.disabled = false
	_submit.disabled = false
	body.mouse_behavior_recursive = Control.MOUSE_BEHAVIOR_INHERITED
	body.focus_behavior_recursive = Control.FOCUS_BEHAVIOR_INHERITED
	if int(response.get("_status", 0)) != 200:
		_submit.text = "重新导出"
		_notice.text = "导出失败 · " + str(response.get("error", "请检查目录后重试"))
		_body_scroll.ensure_control_visible.call_deferred(_notice)
		return
	_result = str(response.export_dir)
	set_title("发行包已导出" if _purpose.selected > 0 else "个人试玩版已导出", subtitle_text)
	for child in body.get_children():
		child.hide()
	body.add_child(_description(_result))
	var contents := [
		["executable_path", "Windows 桌面版", "打开 windows 文件夹，运行其中的应用程序。"],
		["web_path", "网页版", "将整个 web 目录部署到静态网站，入口为 index.html。" if _purpose.selected > 0 else "仅限本机试玩，请勿公开上传。"],
		["storypack_path", "独立故事包", "用独立播放器打开 game.storypack。"],
	]
	var count := 0
	for item in contents:
		if response.get(item[0]):
			count += 1
			body.add_child(UITheme.label(item[1], "accent", "font_size_base", true))
			body.add_child(_description(item[2]))
	card_size.y = 308 + count * 70
	_fit_card.call_deferred()
	_cancel.text = "完成"
	_submit.text = "打开文件夹"
	_submit.icon_name = "folder-open"


func close() -> void:
	if not _busy:
		super.close()
