class_name ThemeRegistry
extends RefCounted
## L1 声明式客户端与舞台主题构建器：支持全局 ui_scale 缩放、标题衬线/楷体与正文双字体族、书卷质感边框。

const DEFAULT_COLORS: Dictionary = {
	"bg_primary": "#10141D",
	"bg_panel": "#181E2B",
	"bg_elevated": "#222A3B",
	"text_primary": "#F1F5F9",
	"text_muted": "#94A3B8",
	"accent": "#C99A5B",
	"accent_hover": "#E2B574",
	"dialogue_bg": "#0F131CEB",
	"border": "#3A465E",
}

const CJK_BODY_FONTS: Array[String] = [
	"Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", "SimHei"
]
const CJK_TITLE_FONTS: Array[String] = [
	"STZhongsong", "Songti SC", "SimSun", "KaiTi", "STKaiti", "Microsoft YaHei UI"
]
const NATIVE_TEXT_CONTROLS: Array[String] = [
	"Label", "Button", "LineEdit", "TextEdit", "ItemList", "CheckBox", "OptionButton", "RichTextLabel",
]
static var _native_themes: Array[WeakRef] = []


static func default_theme_spec() -> Dictionary:
	return {
		"id": "default_ink_dark",
		"name": "墨韵鎏金（内置深色）",
		"colors": DEFAULT_COLORS.duplicate(),
		"metrics": {
			"corner_radius": 8,
			"ui_scale": 1.0,
			"font_size_base": 17,
			"font_size_dialogue": 28,
			"font_size_name": 24,
			"font_size_hud": 15,
			"dialogue_opacity": 0.91,
		},
		"assets": {},
	}


static func _col(colors: Dictionary, key: String) -> Color:
	var raw: String = str(colors.get(key, DEFAULT_COLORS.get(key, "#FFFFFF")))
	return Color.from_string(raw, Color.WHITE)


static func _make_box(
	bg: Color, border: Color, radius: int, pad_h: int = 14, pad_v: int = 9,
	bw_l: int = 1, bw_t: int = 1, bw_r: int = 1, bw_b: int = 1, shadow_a: float = 0.0
) -> StyleBoxFlat:
	var sb: StyleBoxFlat = StyleBoxFlat.new()
	sb.bg_color = bg
	sb.border_color = border
	sb.border_width_left = bw_l; sb.border_width_top = bw_t
	sb.border_width_right = bw_r; sb.border_width_bottom = bw_b
	sb.set_corner_radius_all(maxi(0, radius))
	sb.content_margin_left = pad_h; sb.content_margin_right = pad_h
	sb.content_margin_top = pad_v; sb.content_margin_bottom = pad_v
	if shadow_a > 0.01:
		sb.shadow_color = Color(0, 0, 0, shadow_a)
		sb.shadow_size = 10
		sb.shadow_offset = Vector2(0, 3)
	return sb


static func load_external_texture(base_dir: String, rel_path: String) -> Texture2D:
	if base_dir == "" or rel_path == "" or rel_path.find("..") != -1:
		return null
	var full: String = base_dir.path_join(rel_path)
	if not FileAccess.file_exists(full):
		return null
	var img: Image = Image.load_from_file(full)
	if img == null or img.is_empty():
		return null
	return ImageTexture.create_from_image(img)


static func load_font_or_fallback(base_dir: String, rel_path: String, is_title: bool = false) -> Font:
	if base_dir != "" and rel_path != "" and rel_path.find("..") == -1:
		var fp: String = base_dir.path_join(rel_path)
		if FileAccess.file_exists(fp):
			var ff: FontFile = FontFile.new()
			if ff.load_dynamic_font(fp) == OK:
				return ff
	var sys_font: SystemFont = SystemFont.new()
	sys_font.font_names = PackedStringArray(CJK_TITLE_FONTS if is_title else CJK_BODY_FONTS)
	if is_title:
		sys_font.font_weight = 600
	return sys_font


static func apply_project_theme() -> void:
	# CanvasLayer 和独立弹窗会截断父控件的主题继承，项目主题可覆盖这些入口。
	var project_theme := ThemeDB.get_project_theme()
	if project_theme == null:
		return
	var native := build_godot_theme({
		"colors": UITheme.colors, "metrics": UITheme.metrics,
		"appearance": "light" if UITheme.is_light else "dark",
	}, UITheme.user_scale)
	project_theme.clear()
	project_theme.merge_with(native)
	project_theme.set_meta("n2s_base_text", native.get_meta("n2s_base_text"))


static func build_godot_theme(spec: Dictionary, extra_scale: float = 1.0) -> Theme:
	var colors: Dictionary = DEFAULT_COLORS.duplicate()
	var user_cols: Variant = spec.get("colors", {})
	if typeof(user_cols) == TYPE_DICTIONARY:
		for k in user_cols.keys():
			colors[str(k)] = user_cols[k]
	var metrics: Dictionary = spec.get("metrics", {}) if typeof(spec.get("metrics")) == TYPE_DICTIONARY else {}
	var radius: int = int(metrics.get("corner_radius", 8))
	var spec_scale: float = float(metrics.get("ui_scale", 1.0))
	var total_scale: float = clampf(spec_scale * extra_scale, 0.80, 1.50)
	var base_fsize: int = int(round(float(metrics.get("font_size_base", 17)) * total_scale))

	var base_dir: String = str(spec.get("dir", ""))
	var assets: Dictionary = spec.get("assets", {}) if typeof(spec.get("assets")) == TYPE_DICTIONARY else {}

	var theme: Theme = Theme.new()
	var font_rel: String = str(assets.get("font_body", assets.get("font", "")))
	var font_res: Font = null
	if font_rel != "":
		font_res = load_font_or_fallback(base_dir, font_rel, false)
	else:
		UITheme.ensure_initialized()
		font_res = UITheme.reading_font("body", false, "")

	var c_bg: Color = _col(colors, "bg_primary")
	var c_panel: Color = _col(colors, "bg_panel")
	var c_elev: Color = _col(colors, "bg_elevated")
	var c_txt: Color = _col(colors, "text_primary")
	var c_muted: Color = _col(colors, "text_muted")
	var c_acc: Color = _col(colors, "accent")
	var c_acc_hi: Color = _col(colors, "accent_hover")
	var c_border: Color = _col(colors, "border")

	var rule := StyleBoxLine.new()
	rule.color = Color(c_border, 0.55)
	theme.set_stylebox("separator", "HSeparator", rule)
	theme.set_constant("separation", "HSeparator", 1)
	theme.set_stylebox("panel", "Panel", _make_box(c_bg, c_bg, 0, 0, 0, 0, 0, 0, 0))
	theme.set_stylebox("panel", "PanelContainer", _make_box(c_panel, c_border, radius, 16, 12, 1, 2, 1, 1, 0.24))
	theme.set_stylebox("normal", "Button", _make_box(c_elev, c_border, radius, 16, 9, 2, 1, 1, 1))
	theme.set_stylebox("hover", "Button", _make_box(c_acc.darkened(0.28), c_acc_hi, radius, 16, 9, 3, 1, 1, 1))
	theme.set_stylebox("pressed", "Button", _make_box(c_acc, c_acc_hi, radius, 16, 9, 3, 1, 1, 1))
	theme.set_stylebox("disabled", "Button", _make_box(c_panel.darkened(0.1), Color(c_border.r, c_border.g, c_border.b, 0.4), radius, 16, 9))
	theme.set_stylebox("normal", "LineEdit", _make_box(c_bg, c_border, radius, 12, 8))
	theme.set_stylebox("focus", "LineEdit", _make_box(c_bg, c_acc, radius, 12, 8, 2, 1, 1, 1))
	theme.set_stylebox("normal", "TextEdit", _make_box(c_bg, c_border, radius, 12, 10))
	theme.set_stylebox("panel", "ItemList", _make_box(c_bg, c_border, radius, 10, 10))
	theme.set_stylebox("panel", "TabContainer", _make_box(c_panel, c_border, radius, 16, 14, 1, 2, 1, 1))
	theme.set_stylebox("tab_selected", "TabContainer", _make_box(c_acc.darkened(0.22), c_acc, radius, 18, 9, 1, 3, 1, 0))
	theme.set_stylebox("tab_unselected", "TabContainer", _make_box(c_elev, c_border, radius, 18, 9))
	theme.set_stylebox("panel", "PopupMenu", _make_box(c_elev, c_acc, radius, 10, 10, 1, 1, 1, 1, 0.35))
	var cb_empty: StyleBoxEmpty = StyleBoxEmpty.new()
	cb_empty.content_margin_left = 6; cb_empty.content_margin_right = 6
	cb_empty.content_margin_top = 4; cb_empty.content_margin_bottom = 4
	for st_name in ["normal", "hover", "pressed", "hover_pressed", "focus", "disabled"]:
		theme.set_stylebox(st_name, "CheckBox", cb_empty)

	theme.set_color("font_placeholder_color", "LineEdit", c_muted)
	theme.set_color("font_placeholder_color", "TextEdit", c_muted)
	theme.set_color("font_disabled_color", "Button", c_muted)
	if spec.get("appearance", "light" if c_bg.get_luminance() > 0.48 else "dark") == "light":
		_style_light_controls(theme, colors, radius)
	theme.set_meta("n2s_base_text", {"font": font_res, "size": base_fsize, "color": c_txt})
	_apply_native_font_preferences(theme)
	_prune_native_themes()
	_native_themes.append(weakref(theme))
	return theme


static func _style_light_controls(theme: Theme, colors: Dictionary, radius: int) -> void:
	var paper := _col(colors, "bg_panel")
	var elevated := _col(colors, "bg_elevated")
	var ink := _col(colors, "text_primary")
	var muted := _col(colors, "text_muted")
	var accent := _col(colors, "accent")
	var border := _col(colors, "border")
	var hover := paper.lerp(accent, 0.09)
	var selected := paper.lerp(accent, 0.16)
	var focus := _make_box(Color.TRANSPARENT, accent, radius, 0, 0)
	var hover_row := _make_box(hover, border, radius, 6, 4, 0, 0, 0, 0)
	var selected_row := _make_box(selected, accent, radius, 6, 4, 2, 0, 0, 0)
	for cls in ["Button", "OptionButton"]:
		theme.set_stylebox("hover", cls, _make_box(hover, accent, radius, 16, 9))
		theme.set_stylebox("pressed", cls, _make_box(selected, accent, radius, 16, 9))
		theme.set_stylebox("focus", cls, focus)
	for cls in ["Button", "OptionButton", "CheckBox"]:
		theme.set_color("font_focus_color", cls, ink)
		theme.set_color("font_hover_color", cls, ink)
		theme.set_color("font_pressed_color", cls, accent)
		theme.set_color("font_hover_pressed_color", cls, accent)
		theme.set_color("font_disabled_color", cls, muted)

	var popup := _make_box(paper, border, radius, 8, 8)
	for cls in ["PopupMenu", "PopupPanel", "TooltipPanel"]:
		theme.set_stylebox("panel", cls, popup)
	theme.set_stylebox("hover", "PopupMenu", hover_row)
	theme.set_color("font_color", "PopupMenu", ink)
	theme.set_color("font_hover_color", "PopupMenu", accent)
	for key in ["font_disabled_color", "font_accelerator_color", "font_separator_color"]:
		theme.set_color(key, "PopupMenu", muted)
	theme.set_color("font_color", "TooltipLabel", ink)
	var icon_size := UITheme.px(9)
	for cls in ["PopupMenu", "CheckBox"]:
		for key in ["checked", "radio_checked", "unchecked", "radio_unchecked"]:
			var checked: bool = key in ["checked", "radio_checked"]
			var glyph := "check-circle" if checked else "circle"
			theme.set_icon(key, cls, UITheme.icon(glyph, accent if checked else muted, icon_size))
			theme.set_icon(key + "_disabled", cls, UITheme.icon(glyph, muted, icon_size))
	theme.set_icon("arrow", "OptionButton", UITheme.icon("chevron-down", muted, icon_size))

	theme.set_stylebox("panel", "Tree", theme.get_stylebox("panel", "ItemList"))
	for cls in ["ItemList", "Tree"]:
		theme.set_stylebox("hovered", cls, hover_row)
		for key in ["selected", "selected_focus", "hovered_selected", "hovered_selected_focus"]:
			theme.set_stylebox(key, cls, selected_row)
		for key in ["focus", "cursor", "cursor_unfocused"]:
			theme.set_stylebox(key, cls, focus)
		theme.set_color("font_color", cls, ink)
		theme.set_color("font_hovered_color", cls, ink)
		theme.set_color("font_selected_color", cls, accent)
		theme.set_color("font_hovered_selected_color", cls, accent)
	for cls in ["TabContainer", "TabBar"]:
		theme.set_stylebox("tab_selected", cls, _make_box(selected, accent, radius, 18, 9, 1, 3, 1, 0))
		theme.set_stylebox("tab_unselected", cls, _make_box(elevated, border, radius, 18, 9))
		theme.set_stylebox("tab_hovered", cls, _make_box(hover, border, radius, 18, 9))
		theme.set_stylebox("tab_disabled", cls, _make_box(paper, border, radius, 18, 9))
		theme.set_stylebox("tab_focus", cls, focus)
		theme.set_color("font_selected_color", cls, accent)
		theme.set_color("font_unselected_color", cls, ink)
		theme.set_color("font_hovered_color", cls, ink)
		theme.set_color("font_disabled_color", cls, muted)
	for cls in ["LineEdit", "TextEdit"]:
		theme.set_stylebox("read_only", cls, _make_box(paper, border, radius, 12, 8))
		theme.set_color("selection_color", cls, selected)
		theme.set_color("font_selected_color", cls, ink)
		theme.set_color("caret_color", cls, accent)
	theme.set_color("font_uneditable_color", "LineEdit", muted)
	theme.set_color("font_readonly_color", "TextEdit", muted)
	var track := _make_box(elevated, border, 4, 4, 4, 0, 0, 0, 0)
	var thumbs := {"grabber": border.lerp(muted, 0.4), "grabber_highlight": muted, "grabber_pressed": accent}
	for cls in ["VScrollBar", "HScrollBar"]:
		for key in ["scroll", "scroll_focus"]:
			theme.set_stylebox(key, cls, track)
		for key: String in thumbs:
			theme.set_stylebox(key, cls, _make_box(thumbs[key], border, 4, 4, 4, 0, 0, 0, 0))


static func _prune_native_themes() -> void:
	_native_themes = _native_themes.filter(func(ref: WeakRef) -> bool: return ref.get_ref() != null)


static func refresh_native_font_preferences() -> void:
	var project_theme := ThemeDB.get_project_theme()
	if project_theme != null and project_theme.has_meta("n2s_base_text"):
		_apply_native_font_preferences(project_theme)
	_prune_native_themes()
	for ref in _native_themes:
		_apply_native_font_preferences(ref.get_ref() as Theme)


static func _apply_native_font_preferences(theme: Theme) -> void:
	var base: Dictionary = theme.get_meta("n2s_base_text")
	var font_size: int = maxi(11, roundi(float(base["size"]) * UITheme.interface_font_scale))
	var color: Color = Color.from_string(UITheme.interface_font_color, base["color"])
	theme.default_font = base["font"] if UITheme.interface_font_family == "" else UITheme.font("body")
	theme.default_font_size = font_size
	for cls in NATIVE_TEXT_CONTROLS:
		theme.set_color("font_color", cls, color)
		theme.set_font_size("font_size", cls, font_size)
	theme.set_font_size("normal_font_size", "RichTextLabel", font_size)
	theme.set_font_size("bold_font_size", "RichTextLabel", font_size + 1)
	theme.set_color("default_color", "RichTextLabel", color)
