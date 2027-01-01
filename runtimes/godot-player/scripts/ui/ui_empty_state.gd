class_name UIEmptyState
extends VBoxContainer
## 空状态：图标 + 标题 + 说明 + 可选操作按钮。

signal action_pressed

var _icon: UIIcon
var _title: Label
var _desc: Label
var _action: UIButton


func _init(p_icon: String = "inbox", p_title: String = "", p_desc: String = "", p_action: String = "", poster: Texture2D = null) -> void:
	alignment = BoxContainer.ALIGNMENT_CENTER
	add_theme_constant_override("separation", UITheme.space(3))
	size_flags_vertical = Control.SIZE_EXPAND_FILL
	size_flags_horizontal = Control.SIZE_EXPAND_FILL
	if poster:
		var cover := TextureRect.new()
		cover.texture = poster
		cover.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		cover.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_COVERED
		cover.resized.connect(func() -> void:
			# 同排封面按 2:1 显示，避免原图比例影响下方按钮的位置。
			cover.custom_minimum_size.y = minf(UITheme.px(420), roundf(cover.size.x / 2.0))
		)
		add_child(cover)
	else:
		_icon = UIIcon.new(p_icon if UITheme.has_icon(p_icon) else "package", "muted", 44)
		_icon.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
		add_child(_icon)
	_title = Label.new()
	_title.text = p_title
	_title.visible = p_title != ""
	_title.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	add_child(_title)
	_desc = Label.new()
	_desc.text = p_desc
	_desc.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_desc.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_desc.custom_minimum_size = Vector2(320, 0)
	_desc.visible = p_desc != ""
	add_child(_desc)
	_action = UIButton.new(p_action, "primary")
	_action.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
	_action.visible = p_action != ""
	_action.pressed.connect(func() -> void: action_pressed.emit())
	add_child(_action)
	add_to_group(UITheme.GROUP)
	refresh_theme()


func refresh_theme() -> void:
	if _title == null:
		return
	_title.add_theme_font_override("font", UITheme.font("title"))
	_title.add_theme_font_size_override("font_size", UITheme.fsize("font_size_base") + 3)
	_title.add_theme_color_override("font_color", UITheme.col("text_primary"))
	_desc.add_theme_font_size_override("font_size", UITheme.fsize())
	_desc.add_theme_color_override("font_color", UITheme.col("text_muted"))
