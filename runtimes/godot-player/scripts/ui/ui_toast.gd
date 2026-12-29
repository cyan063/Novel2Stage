class_name UIToast
extends PanelContainer
## 非阻塞提示：按语气着色并自动淡出。用 `UIToast.show_on(parent, text, tone)` 调用。

var _label: Label
var _icon: UIIcon
var _tone: String = "neutral"
var _lifetime: float = 2.6


static func show_on(host: Node, message: String, tone: String = "neutral", seconds: float = 2.6) -> UIToast:
	var toast: UIToast = UIToast.new(message, tone, seconds)
	host.add_child(toast)
	toast.set_anchors_and_offsets_preset(Control.PRESET_CENTER_TOP, Control.PRESET_MODE_MINSIZE, 36)
	return toast


func _init(p_text: String = "", p_tone: String = "neutral", p_seconds: float = 2.6) -> void:
	_tone = p_tone
	_lifetime = p_seconds
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	z_index = 200
	var row: HBoxContainer = HBoxContainer.new()
	row.add_theme_constant_override("separation", UITheme.space(2))
	add_child(row)
	var icon_name: String = {"success": "check-circle", "warning": "alert-triangle",
		"danger": "alert-circle", "info": "info"}.get(p_tone, "sparkles")
	_icon = UIIcon.new(icon_name, p_tone if p_tone != "neutral" else "accent", 18)
	row.add_child(_icon)
	_label = Label.new()
	_label.text = p_text
	row.add_child(_label)
	add_to_group(UITheme.GROUP)
	refresh_theme()


func _ready() -> void:
	modulate.a = 0.0
	var tw: Tween = create_tween()
	var d: float = UITheme.dur("normal")
	tw.tween_property(self, "modulate:a", 1.0, d)
	tw.tween_interval(_lifetime)
	tw.tween_property(self, "modulate:a", 0.0, d * 1.5)
	tw.tween_callback(queue_free)


func refresh_theme() -> void:
	add_theme_stylebox_override("panel", UITheme.style("toast"))
	_label.add_theme_color_override("font_color", UITheme.col("text_primary"))
	_label.add_theme_font_size_override("font_size", UITheme.fsize())
	_label.add_theme_font_override("font", UITheme.font("body"))