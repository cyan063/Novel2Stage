class_name UIInputStyle
extends RefCounted
## 为 Godot 原生输入控件套用主题样式（LineEdit / TextEdit / SpinBox / OptionButton / CheckBox / RichTextLabel 只读区）。
## 原生控件无法子类化成主题组件时，用这个静态助手统一外观，并在主题切换时由所属容器重新调用。

static func apply(ctrl: Control) -> void:
	if ctrl is LineEdit:
		_line_edit(ctrl)
	elif ctrl is TextEdit:
		_text_edit(ctrl)
	elif ctrl is SpinBox:
		_line_edit((ctrl as SpinBox).get_line_edit())
	elif ctrl is OptionButton:
		_option(ctrl)
	elif ctrl is CheckBox:
		_check(ctrl)


static func _common_colors(ctrl: Control) -> void:
	ctrl.add_theme_color_override("font_color", UITheme.col("text_primary"))
	ctrl.add_theme_color_override("font_selected_color", UITheme.col("text_primary"))
	ctrl.add_theme_color_override("font_placeholder_color", UITheme.col("text_muted", 0.7))
	ctrl.add_theme_color_override("caret_color", UITheme.col("accent"))
	ctrl.add_theme_color_override("selection_color", UITheme.col("accent", 0.16 if UITheme.is_light else 0.35))
	ctrl.add_theme_font_override("font", UITheme.font("body"))
	ctrl.add_theme_font_size_override("font_size", UITheme.fsize())


static func _line_edit(edit: LineEdit) -> void:
	edit.add_theme_stylebox_override("normal", UITheme.style("input"))
	edit.add_theme_stylebox_override("focus", UITheme.style("input:focus"))
	edit.add_theme_stylebox_override("read_only", UITheme.style_with("input", {"bg": UITheme.col("bg_panel", 0.5)}))
	_common_colors(edit)


static func _text_edit(edit: TextEdit) -> void:
	edit.add_theme_stylebox_override("normal", UITheme.style_with("input", {"pad_v": float(UITheme.space(3))}))
	edit.add_theme_stylebox_override("focus", UITheme.style_with("input:focus", {"pad_v": float(UITheme.space(3))}))
	edit.add_theme_stylebox_override("read_only", UITheme.style_with("input", {"bg": UITheme.col("bg_panel", 0.5)}))
	_common_colors(edit)
	edit.add_theme_color_override("current_line_color", UITheme.col("accent", 0.06))


static func _option(opt: OptionButton) -> void:
	opt.add_theme_stylebox_override("normal", UITheme.style_with("input", {"pad_h": float(UITheme.space(3.5))}))
	opt.add_theme_stylebox_override("hover", UITheme.style_with("input:focus", {"pad_h": float(UITheme.space(3.5))}))
	opt.add_theme_stylebox_override("pressed", UITheme.style_with("input:focus", {"pad_h": float(UITheme.space(3.5))}))
	opt.add_theme_stylebox_override("focus", UITheme.style("focus"))
	opt.add_theme_stylebox_override("disabled", UITheme.style_with("input", {"bg": UITheme.col("bg_panel", 0.4)}))
	opt.add_theme_color_override("font_color", UITheme.col("text_primary"))
	opt.add_theme_color_override("font_focus_color", UITheme.col("text_primary"))
	opt.add_theme_color_override("font_hover_color", UITheme.col("text_primary"))
	opt.add_theme_color_override("font_pressed_color", UITheme.col("accent"))
	opt.add_theme_color_override("font_hover_pressed_color", UITheme.col("accent"))
	opt.add_theme_color_override("font_disabled_color", UITheme.col("text_muted"))
	opt.add_theme_font_override("font", UITheme.font("body"))
	opt.add_theme_font_size_override("font_size", UITheme.fsize())
	opt.add_theme_icon_override("arrow", UITheme.icon("chevron-down", UITheme.col("text_muted"), UITheme.px(16)))
	var popup: PopupMenu = opt.get_popup()
	popup.add_theme_stylebox_override("panel", UITheme.style_with("modal", {"pad_h": 6.0, "pad_v": 6.0, "radius": 8.0}))
	popup.add_theme_stylebox_override("hover", UITheme.style_with("segment:selected", {"pad_h": 10.0, "pad_v": 6.0}))
	popup.add_theme_color_override("font_color", UITheme.col("text_primary"))
	popup.add_theme_color_override("font_hover_color", UITheme.col("text_primary"))
	popup.add_theme_font_override("font", UITheme.font("body"))
	popup.add_theme_font_size_override("font_size", UITheme.fsize())


static func _check(chk: CheckBox) -> void:
	var empty: StyleBoxEmpty = StyleBoxEmpty.new()
	for st_name in ["normal", "hover", "pressed", "hover_pressed", "disabled"]:
		chk.add_theme_stylebox_override(st_name, empty)
	chk.add_theme_stylebox_override("focus", UITheme.style("focus"))
	chk.add_theme_color_override("font_color", UITheme.col("text_primary"))
	chk.add_theme_color_override("font_focus_color", UITheme.col("text_primary"))
	chk.add_theme_color_override("font_hover_color", UITheme.col("text_primary"))
	chk.add_theme_color_override("font_pressed_color", UITheme.col("text_primary"))
	chk.add_theme_color_override("font_hover_pressed_color", UITheme.col("text_primary"))
	chk.add_theme_font_override("font", UITheme.font("body"))
	chk.add_theme_font_size_override("font_size", UITheme.fsize())
	# UITheme rasterizes at 2× and CheckBox draws the texture at native size.
	var side := UITheme.px(11)
	chk.add_theme_constant_override("h_separation", UITheme.space(2))
	for suffix in ["", "_disabled"]:
		var tint := UITheme.col("accent" if suffix == "" else "text_muted")
		chk.add_theme_icon_override("checked" + suffix, UITheme.icon("check-square", tint, side))
		chk.add_theme_icon_override("unchecked" + suffix, UITheme.icon("square", UITheme.col("text_muted"), side))
