class_name VNStyle
extends RefCounted
## 动态令牌与排版度量驱动的视觉小说样式工厂（支持字号无级缩放、双字体族、对话框不透明度与动态富文本）。

const ThemeRegistryScript = preload("res://scripts/core/theme_registry.gd")

static var IS_LIGHT: bool = false
static var CORNER_RADIUS: int = 10
static var UI_SCALE: float = 1.0
static var DIALOGUE_OPACITY: float = 0.91
static var FSIZE_DIALOGUE: int = 28
static var FSIZE_NAME: int = 24
static var FSIZE_HUD: int = 15
static var FSIZE_TITLE_H1: int = 48
static var FSIZE_CHOICE: int = 20

static var FONT_BODY: Font = null
static var FONT_TITLE: Font = null

static var COL_BG_PRIMARY: Color = Color("#0D121B")
static var COL_GOLD: Color = Color("#E6B46A")
static var COL_GOLD_SOFT: Color = Color(0.90, 0.71, 0.42, 0.48)
static var COL_SECONDARY: Color = Color("#7DD3FC")
static var COL_TEXT_MAIN: Color = Color("#F3F5F8")
static var COL_TEXT_SUB: Color = Color("#94A3B8")
static var COL_TEXT_MUTED: Color = Color("#64748B")
static var COL_PANEL_DARK: Color = Color(0.055, 0.068, 0.098, 0.92)
static var COL_PANEL_DEEP: Color = Color(0.042, 0.052, 0.078, 0.96)
static var COL_CARD_BG: Color = Color(0.072, 0.090, 0.132, 0.94)
static var COL_DIALOGUE_BG: Color = Color(0.048, 0.060, 0.088, 0.91)
static var COL_HOVER_TEXT: Color = Color("#FEF3C7")

static var _active_spec: Dictionary = {}
static var _tex_overrides: Dictionary = {}


static func scaled(px: int) -> int:
	return maxi(11, int(round(float(px) * UI_SCALE)))


static func apply_theme_spec(
	spec: Dictionary, loader: Node = null, pkg: Dictionary = {},
	user_scale: float = 1.0, user_dlg_opacity: float = -1.0
) -> void:
	_active_spec = spec.duplicate(true)
	_tex_overrides.clear()
	var colors: Dictionary = spec.get("colors", {}) if typeof(spec.get("colors")) == TYPE_DICTIONARY else {}
	var metrics: Dictionary = spec.get("metrics", {}) if typeof(spec.get("metrics")) == TYPE_DICTIONARY else {}
	var assets: Dictionary = spec.get("assets", {}) if typeof(spec.get("assets")) == TYPE_DICTIONARY else {}
	var base_dir: String = str(spec.get("dir", ""))

	CORNER_RADIUS = clampi(int(metrics.get("corner_radius", 10)), 0, 24)
	var theme_scale: float = float(metrics.get("ui_scale", 1.0))
	UI_SCALE = clampf(theme_scale * user_scale, 0.80, 1.45)

	var base_dlg_op: float = float(metrics.get("dialogue_opacity", 0.91))
	DIALOGUE_OPACITY = clampf(user_dlg_opacity if user_dlg_opacity >= 0.30 else base_dlg_op, 0.45, 0.99)

	FSIZE_DIALOGUE = scaled(int(metrics.get("font_size_dialogue", metrics.get("font_size_body", 27))))
	if FSIZE_DIALOGUE < scaled(25):
		FSIZE_DIALOGUE = scaled(27)
	FSIZE_NAME = scaled(int(metrics.get("font_size_name", 23)))
	FSIZE_HUD = scaled(int(metrics.get("font_size_hud", 15)))
	FSIZE_TITLE_H1 = scaled(int(metrics.get("font_size_title", 48)))
	FSIZE_CHOICE = scaled(int(metrics.get("font_size_choice", 20)))

	var body_font_rel: String = str(assets.get("font_body", assets.get("font", "")))
	var title_font_rel: String = str(assets.get("font_title", assets.get("font", "")))
	UITheme.ensure_initialized()
	FONT_BODY = ThemeRegistryScript.load_font_or_fallback(base_dir, body_font_rel, false) if body_font_rel != "" else UITheme.font("body")
	FONT_TITLE = ThemeRegistryScript.load_font_or_fallback(base_dir, title_font_rel, true) if title_font_rel != "" else UITheme.font("title", true)

	COL_BG_PRIMARY = Color.from_string(str(colors.get("bg_primary", "#0D121B")), Color("#0D121B"))
	IS_LIGHT = (COL_BG_PRIMARY.get_luminance() > 0.48)

	if IS_LIGHT:
		COL_GOLD = Color.from_string(str(colors.get("accent", "#8C3A2B")), Color("#8C3A2B"))
		COL_GOLD_SOFT = Color(COL_GOLD.r, COL_GOLD.g, COL_GOLD.b, 0.48)
		COL_SECONDARY = Color("#24596E")
		COL_TEXT_MAIN = Color.from_string(str(colors.get("text_primary", "#231E1B")), Color("#231E1B"))
		COL_TEXT_SUB = Color.from_string(str(colors.get("text_muted", "#5A5048")), Color("#5A5048"))
		COL_TEXT_MUTED = Color(COL_TEXT_SUB.r, COL_TEXT_SUB.g, COL_TEXT_SUB.b, 0.72)
		var p_col: Color = Color.from_string(str(colors.get("bg_panel", "#FAF7F0")), Color("#FAF7F0"))
		COL_PANEL_DARK = Color(p_col.r, p_col.g, p_col.b, 0.94)
		COL_PANEL_DEEP = Color(p_col.r, p_col.g, p_col.b, 0.98)
		var e_col: Color = Color.from_string(str(colors.get("bg_elevated", "#EFE8DA")), Color("#EFE8DA"))
		COL_CARD_BG = Color(e_col.r, e_col.g, e_col.b, 0.95)
		var d_raw: Color = Color.from_string(str(colors.get("dialogue_bg", "#FAF6ED")), Color("#FAF6ED"))
		COL_DIALOGUE_BG = Color(d_raw.r, d_raw.g, d_raw.b, DIALOGUE_OPACITY)
		COL_HOVER_TEXT = COL_GOLD.darkened(0.16)
	else:
		var raw_acc: Color = Color.from_string(str(colors.get("accent", "#E6B46A")), Color("#E6B46A"))
		COL_GOLD = Color("#E6B46A") if str(spec.get("id", "default_ink_dark")) == "default_ink_dark" else raw_acc
		COL_GOLD_SOFT = Color(COL_GOLD.r, COL_GOLD.g, COL_GOLD.b, 0.46)
		COL_SECONDARY = Color("#7DD3FC")
		COL_TEXT_MAIN = Color.from_string(str(colors.get("text_primary", "#F3F5F8")), Color("#F3F5F8"))
		COL_TEXT_SUB = Color.from_string(str(colors.get("text_muted", "#A3B1C6")), Color("#A3B1C6"))
		COL_TEXT_MUTED = Color("#64748B")
		COL_PANEL_DARK = Color(0.055, 0.068, 0.098, 0.92)
		COL_PANEL_DEEP = Color(0.042, 0.052, 0.078, 0.96)
		COL_CARD_BG = Color(0.072, 0.090, 0.132, 0.94)
		COL_DIALOGUE_BG = Color(0.045, 0.058, 0.088, DIALOGUE_OPACITY)
		COL_HOVER_TEXT = Color("#FEF3C7")

	var ui_textures: Array[String] = ["dialogue_box", "name_plate", "choice_button", "title_button"]
	for selector in ["dialogue", "nameplate", "mood"]:
		ui_textures.append(str(UITheme.style_props(selector).get("texture", "")))
	for key in assets:
		if key not in ui_textures and not str(key).begins_with("mood_icon_"):
			continue
		var rel: String = str(assets[key])
		if rel == "":
			continue
		var tex: Texture2D = null
		if loader != null and not pkg.is_empty():
			tex = loader.load_texture_rel(pkg, rel)
		if tex == null and base_dir != "" and rel.find("..") == -1:
			var full_p: String = base_dir.path_join(rel)
			if FileAccess.file_exists(full_p):
				var img: Image = Image.load_from_file(full_p)
				if img != null and not img.is_empty():
					tex = ImageTexture.create_from_image(img)
		if tex != null:
			_tex_overrides[key] = tex
			UITheme.set_asset_override(key, tex)


static func make_stylebox(
	bg: Color, border: Color, radius: int = -1,
	bw_l: int = 1, bw_t: int = 1, bw_r: int = 1, bw_b: int = 1,
	pad_h: int = 16, pad_v: int = 10
) -> StyleBoxFlat:
	var sb: StyleBoxFlat = StyleBoxFlat.new()
	sb.bg_color = bg
	sb.border_color = border
	sb.border_width_left = bw_l; sb.border_width_top = bw_t
	sb.border_width_right = bw_r; sb.border_width_bottom = bw_b
	sb.set_corner_radius_all(CORNER_RADIUS if radius < 0 else maxi(0, radius))
	sb.content_margin_left = pad_h; sb.content_margin_right = pad_h
	sb.content_margin_top = pad_v; sb.content_margin_bottom = pad_v
	return sb


static func _make_ninepatch_sb(tex: Texture2D, pad_h: int, pad_v: int) -> StyleBoxTexture:
	var sbt: StyleBoxTexture = StyleBoxTexture.new()
	sbt.texture = tex
	sbt.texture_margin_left = 14; sbt.texture_margin_right = 14
	sbt.texture_margin_top = 14; sbt.texture_margin_bottom = 14
	sbt.content_margin_left = pad_h; sbt.content_margin_right = pad_h
	sbt.content_margin_top = pad_v; sbt.content_margin_bottom = pad_v
	return sbt


static func style_dialogue_box(panel: PanelContainer) -> void:
	if _tex_overrides.has("dialogue_box"):
		panel.add_theme_stylebox_override("panel", _make_ninepatch_sb(_tex_overrides["dialogue_box"], 32, 20))
		return
	var sb: StyleBoxFlat = make_stylebox(
		COL_DIALOGUE_BG, Color(COL_GOLD.r, COL_GOLD.g, COL_GOLD.b, 0.56), -1, 2, 3, 2, 1, 32, 20
	)
	sb.shadow_color = Color(0.0, 0.0, 0.0, 0.22 if IS_LIGHT else 0.58)
	sb.shadow_size = 18
	sb.shadow_offset = Vector2(0, 5)
	panel.add_theme_stylebox_override("panel", sb)


static func style_name_plate(panel: PanelContainer, accent: Color = COL_GOLD) -> void:
	if _tex_overrides.has("name_plate"):
		panel.add_theme_stylebox_override("panel", _make_ninepatch_sb(_tex_overrides["name_plate"], 20, 7))
		return
	var plate_bg: Color = Color(0.97, 0.94, 0.88, 0.98) if IS_LIGHT else Color(0.068, 0.084, 0.125, 0.97)
	var sb: StyleBoxFlat = make_stylebox(
		plate_bg, Color(accent.r, accent.g, accent.b, 0.85), maxi(4, CORNER_RADIUS - 2), 5, 1, 1, 1, 20, 7
	)
	sb.shadow_color = Color(0.0, 0.0, 0.0, 0.16 if IS_LIGHT else 0.44)
	sb.shadow_size = 10
	panel.add_theme_stylebox_override("panel", sb)


static func style_hud_pill(btn: Button, active: bool = false) -> void:
	# 《葬花/三伏》式无框极简字标按钮：平时纯净无边框，悬停与激活浮现底部描金细线
	var normal_sb: StyleBoxFlat = make_stylebox(
		Color(COL_GOLD.r, COL_GOLD.g, COL_GOLD.b, 0.14 if active else 0.0),
		Color(COL_GOLD.r, COL_GOLD.g, COL_GOLD.b, 0.90 if active else 0.0),
		4, 0, 0, 0, 2 if active else 0, 10, 4
	)
	var hover_sb: StyleBoxFlat = make_stylebox(
		Color(COL_GOLD.r, COL_GOLD.g, COL_GOLD.b, 0.12),
		COL_GOLD,
		4, 0, 0, 0, 2, 10, 4
	)
	var press_sb: StyleBoxFlat = make_stylebox(
		Color(COL_GOLD.r, COL_GOLD.g, COL_GOLD.b, 0.22),
		COL_GOLD,
		4, 0, 0, 0, 2, 10, 4
	)
	btn.add_theme_stylebox_override("normal", normal_sb)
	btn.add_theme_stylebox_override("hover", hover_sb)
	btn.add_theme_stylebox_override("pressed", press_sb)
	btn.add_theme_stylebox_override("focus", StyleBoxEmpty.new())
	btn.add_theme_font_size_override("font_size", FSIZE_HUD)
	btn.add_theme_color_override("font_color", COL_GOLD if active else COL_TEXT_SUB)
	btn.add_theme_color_override("font_hover_color", COL_HOVER_TEXT)


static func style_segment_option(btn: Button, selected: bool) -> void:
	var bg: Color = Color(COL_GOLD.r, COL_GOLD.g, COL_GOLD.b, 0.22 if IS_LIGHT else 0.28) if selected else Color(0, 0, 0, 0.18 if not IS_LIGHT else 0.05)
	var bd: Color = COL_GOLD if selected else Color(COL_TEXT_SUB.r, COL_TEXT_SUB.g, COL_TEXT_SUB.b, 0.22)
	btn.add_theme_stylebox_override("normal", make_stylebox(bg, bd, 6, 1, 1, 1, 2 if selected else 1, 16, 6))
	btn.add_theme_stylebox_override("hover", make_stylebox(Color(COL_GOLD.r, COL_GOLD.g, COL_GOLD.b, 0.20), COL_GOLD, 6, 1, 1, 1, 2, 16, 6))
	btn.add_theme_stylebox_override("pressed", make_stylebox(Color(COL_GOLD.r, COL_GOLD.g, COL_GOLD.b, 0.32), COL_GOLD, 6, 1, 1, 1, 2, 16, 6))
	btn.add_theme_stylebox_override("focus", StyleBoxEmpty.new())
	btn.add_theme_font_size_override("font_size", scaled(15))
	btn.add_theme_color_override("font_color", COL_HOVER_TEXT if selected and not IS_LIGHT else (COL_GOLD if selected else COL_TEXT_SUB))
	btn.add_theme_color_override("font_hover_color", COL_HOVER_TEXT)


static func style_title_button(btn: Button, primary: bool = false) -> void:
	if _tex_overrides.has("title_button"):
		var tsb: StyleBoxTexture = _make_ninepatch_sb(_tex_overrides["title_button"], 24, 11)
		btn.add_theme_stylebox_override("normal", tsb)
		btn.add_theme_stylebox_override("hover", tsb)
		btn.add_theme_stylebox_override("pressed", tsb)
	else:
		var bg_n: Color
		var bg_h: Color
		var bd_n: Color = COL_GOLD if primary else (Color(COL_GOLD.r, COL_GOLD.g, COL_GOLD.b, 0.34) if IS_LIGHT else Color(1.0, 1.0, 1.0, 0.22))
		if IS_LIGHT:
			bg_n = Color(0.95, 0.90, 0.81, 0.96) if primary else Color(0.98, 0.96, 0.92, 0.90)
			bg_h = Color(0.91, 0.83, 0.72, 0.99)
		else:
			bg_n = Color(0.18, 0.14, 0.09, 0.90) if primary else Color(0.075, 0.095, 0.140, 0.82)
			bg_h = Color(0.26, 0.20, 0.12, 0.96) if primary else Color(0.135, 0.170, 0.245, 0.94)
		btn.add_theme_stylebox_override("normal", make_stylebox(bg_n, bd_n, -1, 5, 1, 1, 1, 24, 11))
		btn.add_theme_stylebox_override("hover", make_stylebox(bg_h, COL_GOLD, -1, 7, 1, 1, 1, 26, 11))
		btn.add_theme_stylebox_override("pressed", make_stylebox(bg_h.darkened(0.08), COL_GOLD, -1, 7, 1, 1, 1, 26, 11))
		btn.add_theme_stylebox_override("disabled", make_stylebox(Color(COL_PANEL_DARK.r, COL_PANEL_DARK.g, COL_PANEL_DARK.b, 0.45), Color(0.5, 0.5, 0.5, 0.15), -1, 2, 1, 1, 1, 24, 11))
	btn.add_theme_stylebox_override("focus", StyleBoxEmpty.new())
	btn.alignment = HORIZONTAL_ALIGNMENT_LEFT
	btn.add_theme_font_size_override("font_size", scaled(20 if primary else 18))
	btn.add_theme_color_override("font_color", COL_GOLD if (primary and IS_LIGHT) else (Color("#FFFBEB") if primary else COL_TEXT_MAIN))
	btn.add_theme_color_override("font_hover_color", COL_HOVER_TEXT)
	btn.add_theme_color_override("font_disabled_color", COL_TEXT_MUTED)


static func style_choice_button(btn: Button, is_canon: bool) -> void:
	var accent: Color = COL_GOLD if is_canon else COL_SECONDARY
	if _tex_overrides.has("choice_button"):
		var csb: StyleBoxTexture = _make_ninepatch_sb(_tex_overrides["choice_button"], 24, 14)
		btn.add_theme_stylebox_override("normal", csb)
		btn.add_theme_stylebox_override("hover", csb)
	else:
		var bg_n: Color = Color(0.98, 0.96, 0.92, 0.96) if IS_LIGHT else Color(0.068, 0.086, 0.128, 0.94)
		var bg_h: Color = Color(0.94, 0.89, 0.80, 0.99) if IS_LIGHT else Color(0.120, 0.155, 0.220, 0.98)
		btn.add_theme_stylebox_override("normal", make_stylebox(bg_n, Color(accent.r, accent.g, accent.b, 0.56), -1, 6, 1, 1, 1, 24, 14))
		btn.add_theme_stylebox_override("hover", make_stylebox(bg_h, accent, -1, 8, 1, 1, 1, 26, 14))
		btn.add_theme_stylebox_override("pressed", make_stylebox(bg_h.darkened(0.06), accent, -1, 8, 1, 1, 1, 26, 14))
		btn.add_theme_stylebox_override("disabled", make_stylebox(Color(bg_n.r, bg_n.g, bg_n.b, 0.55), Color(0.5, 0.5, 0.5, 0.18), -1, 3, 1, 1, 1, 24, 14))
	btn.add_theme_stylebox_override("focus", StyleBoxEmpty.new())
	btn.alignment = HORIZONTAL_ALIGNMENT_LEFT
	btn.add_theme_font_size_override("font_size", FSIZE_CHOICE)
	btn.add_theme_color_override("font_color", COL_TEXT_MAIN)
	btn.add_theme_color_override("font_hover_color", accent if IS_LIGHT else (Color("#FEF3C7") if is_canon else Color("#E0F2FE")))
	btn.add_theme_color_override("font_disabled_color", COL_TEXT_MUTED)


static func adapt_character_color(raw_hex: String) -> Color:
	var nc: Color = Color.from_string(raw_hex, COL_GOLD) if raw_hex != "" else COL_GOLD
	if nc.s < 0.18:
		return COL_GOLD
	if IS_LIGHT:
		return nc.darkened(nc.v - 0.50) if nc.v > 0.50 else nc
	return nc.lightened(0.86 - nc.v) if nc.v < 0.86 else nc


static func format_dramatic_bbcode(
	raw_text: String, block_type: String, _expr: String, delivery: String,
	enable_fx: bool = true, tint_thought: bool = true
) -> String:
	var esc: String = raw_text.replace("[", "[lb]")
	if not enable_fx:
		return esc
	var emph_hex: String = "#" + COL_GOLD.to_html(false)
	# 将书名号/秘宝括注高亮为强调色
	var regex: RegEx = RegEx.new()
	if regex.compile("(《[^》]+》|【[^】]+】)") == OK:
		esc = regex.sub(esc, "[color=" + emph_hex + "][b]$1[/b][/color]", true)

	if block_type == "thought":
		var th_col: String = "#475569" if IS_LIGHT else "#CBD5E1"
		return "[color=%s]%s[/color]" % [th_col, esc] if tint_thought else esc
	if block_type == "dialogue" and delivery in ["shout", "roar"] and raw_text.length() <= 8:
		return "[shake rate=12.0 level=3]%s[/shake]" % esc
	return esc


static func make_vignette_texture(edge_color: Color = Color(0.02, 0.03, 0.05, 0.62)) -> GradientTexture2D:
	var grad: Gradient = Gradient.new()
	grad.offsets = PackedFloat32Array([0.0, 0.58, 1.0])
	grad.colors = PackedColorArray([
		Color(edge_color.r, edge_color.g, edge_color.b, 0.0),
		Color(edge_color.r, edge_color.g, edge_color.b, edge_color.a * 0.26),
		edge_color,
	])
	var tex: GradientTexture2D = GradientTexture2D.new()
	tex.gradient = grad; tex.width = 256; tex.height = 256
	tex.fill = GradientTexture2D.FILL_RADIAL
	tex.fill_from = Vector2(0.5, 0.48); tex.fill_to = Vector2(1.05, 1.02)
	return tex


static func make_vertical_scrim(top_col: Color, bot_col: Color) -> GradientTexture2D:
	var grad: Gradient = Gradient.new()
	grad.offsets = PackedFloat32Array([0.0, 1.0])
	grad.colors = PackedColorArray([top_col, bot_col])
	var tex: GradientTexture2D = GradientTexture2D.new()
	tex.gradient = grad; tex.width = 64; tex.height = 256
	tex.fill = GradientTexture2D.FILL_LINEAR
	tex.fill_from = Vector2(0.5, 0.0); tex.fill_to = Vector2(0.5, 1.0)
	return tex
