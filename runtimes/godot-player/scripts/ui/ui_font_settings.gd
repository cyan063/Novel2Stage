class_name UIFontSettings
extends VBoxContainer
## Shared font controls for the interface and the reading view.

signal preferences_changed(font_scale: float, family: String, color: String)

const SIZE_PERCENTAGES: Array[int] = [85, 90, 95, 100, 105, 110, 115, 120, 125, 130, 135]

var _size_option: OptionButton
var _family_option: OptionButton
var _picker: ColorPickerButton
var _theme_color_button: UIButton
var _font_scale: float = 1.0
var _custom_color: String = ""
var _pending_color: bool = false
var _dialogue: bool


func _init(dialogue: bool = false) -> void:
	_dialogue = dialogue
	add_to_group(UITheme.GROUP)
	add_theme_constant_override("separation", UITheme.space(2))
	var face_row: HBoxContainer = HBoxContainer.new()
	face_row.add_theme_constant_override("separation", UITheme.space(3))
	add_child(face_row)

	_size_option = OptionButton.new()
	_size_option.fit_to_longest_item = false
	for percent in SIZE_PERCENTAGES:
		_size_option.add_item("%d%%" % percent, percent)
	_size_option.item_selected.connect(func(_index: int) -> void:
		_font_scale = _size_option.get_selected_id() / 100.0
		_emit_preferences()
	)
	face_row.add_child(UIField.new("字号", _size_option))

	_family_option = OptionButton.new()
	_family_option.fit_to_longest_item = false
	_family_option.clip_text = true
	for family: String in UITheme.FONT_FAMILIES:
		if UITheme.valid_font_family(family) != family:
			continue
		_family_option.add_item(UITheme.FONT_FAMILIES[family])
		_family_option.set_item_metadata(_family_option.item_count - 1, family)
	_family_option.item_selected.connect(func(_index: int) -> void: _emit_preferences())
	face_row.add_child(UIField.new("字体", _family_option))

	var color_row: HBoxContainer = HBoxContainer.new()
	color_row.add_theme_constant_override("separation", UITheme.space(2))
	_picker = ColorPickerButton.new()
	_picker.edit_alpha = false
	_picker.edit_intensity = false
	_picker.custom_minimum_size = Vector2(UITheme.px(84), UITheme.px(32))
	_picker.tooltip_text = "选择文字颜色"
	_picker.color_changed.connect(func(_color: Color) -> void: _pending_color = true)
	_picker.popup_closed.connect(func() -> void:
		if _pending_color:
			_pending_color = false
			_custom_color = "#" + _picker.color.to_html(false)
			_theme_color_button.disabled = false
			_emit_preferences()
	)
	color_row.add_child(_picker)
	_theme_color_button = UIButton.new("跟随主题", "secondary")
	_theme_color_button.pressed.connect(func() -> void:
		_custom_color = ""
		refresh_theme()
		_emit_preferences()
	)
	color_row.add_child(_theme_color_button)
	var color_field: UIField = UIField.new("文字颜色" if dialogue else "主文字颜色", color_row)
	if dialogue:
		face_row.add_child(color_field)
	else:
		add_child(color_field)
	if not dialogue:
		var reset: UIButton = UIButton.new("恢复默认字体", "ghost", "rotate-ccw")
		reset.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
		reset.pressed.connect(func() -> void:
			set_values(1.0, "", "")
			_emit_preferences()
		)
		add_child(reset)


func set_values(font_scale: float, family: String, color: String) -> void:
	_font_scale = font_scale
	var percent: int = roundi(font_scale * 20.0) * 5
	_size_option.select(SIZE_PERCENTAGES.find(clampi(percent, 85, 135)))
	_family_option.select(0)
	for index in range(_family_option.item_count):
		if _family_option.get_item_metadata(index) == family:
			_family_option.select(index)
			break
	_custom_color = color
	refresh_theme()


func refresh_theme() -> void:
	var fallback: Color = UITheme.dialogue_text_color("") if _dialogue else UITheme.theme_color("text_primary")
	_picker.color = Color.from_string(_custom_color, fallback)
	_theme_color_button.disabled = _custom_color == ""


func _emit_preferences() -> void:
	preferences_changed.emit(_font_scale, str(_family_option.get_selected_metadata()), _custom_color)
