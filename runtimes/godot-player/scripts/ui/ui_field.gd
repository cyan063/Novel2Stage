class_name UIField
extends VBoxContainer
## 表单行：标签 + 可选说明 + 任意控件。统一输入类控件（LineEdit / TextEdit / SpinBox / OptionButton / CheckBox）的主题。

var _label: Label
var _hint: Label
var control: Control


func _init(p_label: String = "", p_control: Control = null, p_hint: String = "") -> void:
	add_theme_constant_override("separation", UITheme.space(1))
	size_flags_horizontal = Control.SIZE_EXPAND_FILL
	add_to_group(UITheme.GROUP)
	_label = Label.new()
	_label.text = p_label
	_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_label.visible = p_label != ""
	add_child(_label)
	if p_control != null:
		control = p_control
		add_child(p_control)
	_hint = Label.new()
	_hint.text = p_hint
	_hint.visible = p_hint != ""
	_hint.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	add_child(_hint)
	refresh_theme()


func refresh_theme() -> void:
	if _label == null:
		return
	_label.add_theme_font_override("font", UITheme.font("body", true))
	_label.add_theme_font_size_override("font_size", UITheme.fsize("font_size_hud"))
	_label.add_theme_color_override("font_color", UITheme.col("text_muted"))
	_hint.add_theme_font_override("font", UITheme.font("body"))
	_hint.add_theme_font_size_override("font_size", UITheme.fsize("font_size_hud") - 1)
	_hint.add_theme_color_override("font_color", UITheme.col("text_muted", 0.75))
	if control != null:
		UIInputStyle.apply(control)


static func line(placeholder: String = "", text: String = "") -> LineEdit:
	var edit: LineEdit = LineEdit.new()
	edit.placeholder_text = placeholder
	edit.text = text
	edit.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	return edit
