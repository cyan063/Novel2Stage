extends VBoxContainer

signal preview_requested(choice: Dictionary, revision: int)
signal automatic_changed(automatic: bool)

var _options: OptionButton
var _file_button: UIButton
var _file_label: String
var _local_image: Dictionary = {}
var _local_thumbnail: Texture2D
var _thumbnail: TextureRect
var _revision: int


func _init(choices: Array, auto_label: String = "自动参考", file_label: String = "本地图") -> void:
	_file_label = file_label
	add_child(UITheme.label("画风参考图", "text_muted", "font_size_hud"))
	var row := HBoxContainer.new()
	add_child(row)
	_thumbnail = TextureRect.new()
	_thumbnail.custom_minimum_size = Vector2(UITheme.px(48), UITheme.px(40))
	_thumbnail.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	_thumbnail.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	_thumbnail.hide()
	row.add_child(_thumbnail)
	_options = OptionButton.new()
	_options.fit_to_longest_item = false
	_options.clip_text = true
	_options.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_options.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	row.add_child(_options)
	_add_option("自动参考", {})
	_add_option("不使用参考图", {"kind": "none"})
	add_project_references(choices, auto_label)
	_options.item_selected.connect(_request_preview)
	_file_button = UIButton.new(_file_label, "secondary", "folder-open")
	_file_button.pressed.connect(_browse)
	row.add_child(_file_button)


func add_project_references(choices: Array, auto_label: String) -> void:
	_options.set_item_text(0, auto_label)
	_options.get_popup().set_item_tooltip(0, auto_label)
	for choice: Dictionary in choices:
		_add_option(str(choice.get("label", "")), choice)


func update_project_references(choices: Array, auto_label: String) -> void:
	var selected: Dictionary = _options.get_selected_metadata()
	while _options.item_count > 2:
		_options.remove_item(_options.item_count - 1)
	add_project_references(choices, auto_label)
	if not _local_image.is_empty():
		_add_option("本地 · " + str(_local_image["id"]), {"kind": "file"})
	for index in _options.item_count:
		var choice: Dictionary = _options.get_item_metadata(index)
		if (
			choice.get("kind") == selected.get("kind")
			and choice.get("id") == selected.get("id")
			and choice.get("variant") == selected.get("variant")
		):
			_options.select(index)
			_options.tooltip_text = _options.get_item_text(index)
			return
	_options.select(0)
	_request_preview(0)


func set_enabled(enabled: bool) -> void:
	_options.disabled = not enabled
	_file_button.disabled = not enabled


func _add_option(label: String, data: Dictionary) -> void:
	_options.add_item(label)
	_options.set_item_metadata(_options.item_count - 1, data)


func selection() -> Dictionary:
	var selected: Dictionary = _options.get_selected_metadata()
	return _local_image if selected.get("kind") == "file" else selected


func _request_preview(_index: int) -> void:
	automatic_changed.emit(_options.selected == 0)
	_revision += 1
	_set_thumbnail(null)
	_options.tooltip_text = _options.get_item_text(_options.selected)
	var selected: Dictionary = _options.get_selected_metadata()
	match selected.get("kind"):
		"file":
			_set_thumbnail(_local_thumbnail)
		"portrait", "background":
			preview_requested.emit(selected, _revision)


func set_preview(texture: Texture2D, revision: int) -> void:
	if revision == _revision:
		_set_thumbnail(texture)


func _set_thumbnail(texture: Texture2D) -> void:
	_thumbnail.texture = texture
	_thumbnail.visible = texture != null


func _browse() -> void:
	var dialog := FileDialog.new()
	dialog.title = "选择画风参考图"
	dialog.use_native_dialog = true
	dialog.access = FileDialog.ACCESS_FILESYSTEM
	dialog.file_mode = FileDialog.FILE_MODE_OPEN_FILE
	dialog.filters = PackedStringArray(["*.png, *.jpg, *.jpeg, *.webp ; 图片"])
	dialog.file_selected.connect(_load_local)
	dialog.file_selected.connect(func(_path: String) -> void: dialog.queue_free())
	dialog.canceled.connect(dialog.queue_free)
	add_child(dialog)
	dialog.popup_centered(Vector2i(760, 520))


func _load_local(path: String) -> void:
	var image: Image = Image.load_from_file(path)
	if image == null or image.is_empty():
		_file_button.text = "读取失败 · 重选"
		return
	var longest: int = maxi(image.get_width(), image.get_height())
	if longest > 960:
		var ratio: float = 960.0 / longest
		image.resize(maxi(1, roundi(image.get_width() * ratio)), maxi(1, roundi(image.get_height() * ratio)), Image.INTERPOLATE_LANCZOS)
	var label: String = path.get_file()
	var option: int = _options.item_count - 1
	if _local_image.is_empty():
		_add_option("本地 · " + label, {"kind": "file"})
		option += 1
	else:
		_options.set_item_text(option, "本地 · " + label)
	_local_image = {"kind": "file", "id": label, "image": Marshalls.raw_to_base64(image.save_png_to_buffer())}
	_local_thumbnail = ImageTexture.create_from_image(image)
	_options.select(option)
	_request_preview(option)
	_file_button.text = _file_label
