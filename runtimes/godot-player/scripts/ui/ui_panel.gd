class_name UIPanel
extends PanelContainer
## 主题化面板：变体 card / elevated / inset / plain（设计文档 6.9.11）。

@export var variant: String = "card":
	set(value):
		variant = value
		_apply_style()


var extra: Variant = {}:
	set(value):
		extra = value
		_apply_style()


func _init(p_variant: String = "card", p_extra: Variant = {}) -> void:
	extra = p_extra
	variant = p_variant
	add_to_group(UITheme.GROUP)


func _ready() -> void:
	_apply_style()


func refresh_theme() -> void:
	_apply_style()


func _apply_style() -> void:
	var props: Dictionary = {}
	if typeof(extra) == TYPE_CALLABLE and (extra as Callable).is_valid():
		props = (extra as Callable).call()
	elif typeof(extra) == TYPE_DICTIONARY:
		props = extra
	add_theme_stylebox_override("panel", UITheme.style_with("panel." + variant, props) if not props.is_empty() else UITheme.style("panel." + variant))
