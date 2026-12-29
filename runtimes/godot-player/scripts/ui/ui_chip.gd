class_name UIChip
extends PanelContainer
## 小型状态胶囊：语气 neutral / accent / success / warning / danger / info，可带图标。

var _label: Label
var _icon: UIIcon
var tone: String = "neutral":
	set(value):
		tone = value
		_apply_style()
var text: String = "":
	set(value):
		text = value
		if _label != null:
			_label.text = value


func _init(p_text: String = "", p_tone: String = "neutral", p_icon: String = "") -> void:
	var row: HBoxContainer = HBoxContainer.new()
	row.add_theme_constant_override("separation", 4)
	add_child(row)
	_icon = UIIcon.new(p_icon, "muted", 14)
	_icon.visible = p_icon != ""
	row.add_child(_icon)
	_label = Label.new()
	row.add_child(_label)
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	text = p_text
	tone = p_tone
	add_to_group(UITheme.GROUP)


func _ready() -> void:
	_apply_style()


func set_icon(name: String) -> void:
	_icon.icon_name = name
	_icon.visible = name != ""
	_apply_style()


func refresh_theme() -> void:
	_apply_style()


func _apply_style() -> void:
	if _label == null:
		return
	add_theme_stylebox_override("panel", UITheme.style("chip." + tone))
	var c: Color = UITheme.text_color("chip." + tone)
	_label.add_theme_color_override("font_color", c)
	_label.add_theme_font_size_override("font_size", UITheme.fsize("font_size_hud"))
	_label.add_theme_font_override("font", UITheme.font("body"))
	_icon.custom_tint = c
	_icon.refresh_theme()