class_name UIStatusBadge
extends HBoxContainer
## 右上角状态挂件：插件以 "A  ·  B" 形式传入文本，按 `·` 拆成多枚徽标。
## hud_style：dock（带图标的胶囊）/ icons（无描边的玻璃胶囊）/ text（纯文字 + 下划线）。

var _text: String = ""
var _items: Array[String] = []


func _init() -> void:
	visible = false
	z_index = 8
	alignment = BoxContainer.ALIGNMENT_END
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_theme_constant_override("separation", UITheme.space(2))
	add_to_group(UITheme.GROUP)


func set_text(text_str: String) -> void:
	_text = text_str.strip_edges()
	_items.clear()
	for part in _text.split("·", false):
		var item: String = part.strip_edges()
		if item != "":
			_items.append(item)
	_rebuild()


func get_text() -> String:
	return _text


func refresh_theme() -> void:
	_rebuild()


func _icon_for(item: String) -> String:
	if item.begins_with("信任") or item.contains("羁绊"):
		return "heart"
	if item.contains("同盟"):
		return "users"
	if item.contains("铁证"):
		return "sparkles"
	return "star"


func _rebuild() -> void:
	for ch in get_children():
		ch.queue_free()
	visible = not _items.is_empty()
	var kind: String = str(UITheme.lay("hud_style"))
	for item in _items:
		match kind:
			"text":
				var lbl: Label = UITheme.label(item, "accent", "font_size_hud", false, "body")
				var box: PanelContainer = PanelContainer.new()
				box.mouse_filter = Control.MOUSE_FILTER_IGNORE
				box.add_theme_stylebox_override("panel", UITheme.style("badge.text"))
				box.add_child(lbl)
				add_child(box)
			"icons":
				var chip_icons: UIChip = UIChip.new(item, "accent", _icon_for(item))
				chip_icons.add_theme_stylebox_override("panel", UITheme.style("badge.glass"))
				add_child(chip_icons)
			_:
				add_child(UIChip.new(item, "accent", _icon_for(item)))
