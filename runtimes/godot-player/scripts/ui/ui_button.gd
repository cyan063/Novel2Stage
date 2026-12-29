class_name UIButton
extends Button
## 主题化按钮：变体 primary / secondary / ghost / danger / icon / link；支持前置图标（设计文档 6.9.11）。

@export var variant: String = "secondary":
	set(value):
		variant = value
		_apply_style()
@export var icon_name: String = "":
	set(value):
		icon_name = value
		_apply_style()
@export var font_role: String = "body"
@export var font_key: String = "font_size_base"
var selector_prefix: String = "button"
var _focus_ring: bool = true


func _init(p_text: String = "", p_variant: String = "secondary", p_icon: String = "") -> void:
	text = p_text
	variant = p_variant
	icon_name = p_icon
	focus_mode = Control.FOCUS_ALL
	mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	add_to_group(UITheme.GROUP)
	mouse_entered.connect(_on_hover)


func _ready() -> void:
	_apply_style()


func refresh_theme() -> void:
	_apply_style()


func _on_hover() -> void:
	if not disabled:
		UITheme.play_sfx("ui_hover")


func _sel(state: String = "") -> String:
	var base: String = "%s.%s" % [selector_prefix, variant]
	return base if state == "" else base + ":" + state


func _apply_style() -> void:
	UITheme.ensure_initialized()
	add_theme_stylebox_override("normal", UITheme.style(_sel()))
	add_theme_stylebox_override("hover", UITheme.style(_sel("hover")))
	add_theme_stylebox_override("pressed", UITheme.style(_sel("pressed")))
	add_theme_stylebox_override("disabled", UITheme.style(_sel("disabled")))
	add_theme_stylebox_override("focus", UITheme.style("focus") if _focus_ring else StyleBoxEmpty.new())
	var normal_col: Color = UITheme.text_color(_sel())
	var pressed_col: Color = UITheme.text_color(_sel("pressed"))
	add_theme_color_override("font_color", normal_col)
	add_theme_color_override("font_hover_color", UITheme.text_color(_sel("hover")))
	add_theme_color_override("font_pressed_color", pressed_col)
	add_theme_color_override("font_hover_pressed_color", pressed_col)
	add_theme_color_override("font_disabled_color", UITheme.text_color(_sel("disabled")))
	add_theme_color_override("font_focus_color", normal_col)
	add_theme_font_override("font", UITheme.font(font_role, variant == "primary"))
	add_theme_font_size_override("font_size", UITheme.fsize(font_key))
	if icon_name != "":
		var side: int = UITheme.px(UITheme.num("icon_size"))
		icon = UITheme.icon(icon_name, normal_col, side)
		add_theme_constant_override("icon_max_width", side)
		add_theme_constant_override("h_separation", UITheme.space(2))
		expand_icon = false
	else:
		icon = null
