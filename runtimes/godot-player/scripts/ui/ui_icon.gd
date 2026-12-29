class_name UIIcon
extends TextureRect
## 按名称取图标并随主题语义色着色；主题切换时自动刷新（设计文档 6.9.11）。

@export var icon_name: String = "":
	set(value):
		icon_name = value
		_refresh()
@export var tone: String = "text":
	set(value):
		tone = value
		_refresh()
var icon_size: int = -1:
	set(value):
		icon_size = value
		_refresh()
var custom_tint: Color = Color(0, 0, 0, 0)


func _init(p_name: String = "", p_tone: String = "text", p_size: int = -1) -> void:
	expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	icon_name = p_name
	tone = p_tone
	icon_size = p_size
	add_to_group(UITheme.GROUP)


func _ready() -> void:
	_refresh()


func tint_color() -> Color:
	if custom_tint.a > 0.0:
		return custom_tint
	match tone:
		"text":
			return UITheme.col("text_primary")
		"muted":
			return UITheme.col("text_muted")
		"accent":
			return UITheme.col("accent")
	return UITheme.tone_color(tone)


func refresh_theme() -> void:
	_refresh()


func _refresh() -> void:
	if icon_name == "":
		texture = null
		return
	var side: int = icon_size if icon_size > 0 else UITheme.px(UITheme.num("icon_size"))
	texture = UITheme.icon(icon_name, tint_color(), side)
	custom_minimum_size = Vector2(side, side)