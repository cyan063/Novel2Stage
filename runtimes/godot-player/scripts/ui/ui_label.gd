class_name UILabel
extends Label
## 随主题刷新的文本标签：记住语义色键、字号键、字重与字体角色，主题切换时自动重新取值。

var color_key: String = "text_primary"
var size_key: String = "font_size_base"
var size_delta: int = 0
var bold: bool = false
var role: String = "body"


func _init(p_text: String = "", p_color: String = "text_primary", p_size: String = "font_size_base",
		p_bold: bool = false, p_role: String = "body") -> void:
	text = p_text
	color_key = p_color
	size_key = p_size
	bold = p_bold
	role = p_role
	add_to_group(UITheme.GROUP)
	refresh_theme()


func refresh_theme() -> void:
	add_theme_font_override("font", UITheme.font(role, bold))
	add_theme_font_size_override("font_size", maxi(10, UITheme.fsize(size_key) + size_delta))
	add_theme_color_override("font_color", UITheme.col(color_key))