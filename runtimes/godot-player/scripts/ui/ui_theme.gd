class_name UITheme
extends RefCounted
## 客户端 UI 设计系统核心（设计文档 6.9.11）：令牌 → 样式选择器 → 组件。
##
## 业务脚本只通过本类取色、取字体、取样式；主题切换通过 `apply()` 一次生效并广播 `changed`。
## 所有取值都有内置默认，社区主题缺失任何字段都不会导致失败（前向兼容）。

const UI_API: int = 1
const MAX_EXTENDS_DEPTH: int = 4
const DESIGN_W: float = 1920.0
const GROUP: StringName = &"n2s_themed"
const BUILTIN_THEME_DIR: String = "res://themes"
const AUDIO_PREFS_PATH: String = "user://ui_audio.cfg"
const FONT_PREFS_PATH: String = "user://ui_font.cfg"
const FONT_FAMILIES: Dictionary = {
	"": "跟随主题", "sans": "思源黑体", "serif": "思源宋体",
	"yahei": "微软雅黑（系统）", "kaiti": "楷体（系统）",
}
const SYSTEM_FONT_NAMES: Dictionary = {
	"yahei": ["Microsoft YaHei UI", "Microsoft YaHei", "微软雅黑"],
	"kaiti": ["KaiTi", "楷体", "STKaiti", "华文楷体"],
}

const DEFAULT_COLORS: Dictionary = {
	"bg_primary": "#0D121B", "bg_panel": "#151B27", "bg_elevated": "#1E2636",
	"text_primary": "#F1F5F9", "text_muted": "#94A3B8", "accent": "#E6B46A",
	"accent_hover": "#F2CB8E", "border": "#34405A", "dialogue_bg": "#0B0F17E8",
	"success": "#5FBF8A", "warning": "#E0A94B", "danger": "#E0645C", "info": "#6CB4E8",
	"seal": "#B8453A", "overlay": "#05080EC8", "shadow": "#00000066",
}
const DEFAULT_METRICS: Dictionary = {
	"corner_radius": 8.0, "ui_scale": 1.0, "dialogue_opacity": 0.91,
	"spacing_unit": 4.0, "border_width": 1.0, "shadow_size": 14.0, "icon_size": 20.0,
	"font_size_base": 18.0, "font_size_dialogue": 28.0, "font_size_name": 24.0,
	"font_size_hud": 15.0, "font_size_title": 48.0, "font_size_choice": 20.0,
}
const DEFAULT_LAYOUT: Dictionary = {
	"name_plate_style": "side", "dialogue_align": "left", "dialogue_max_width": 1640.0,
	"choice_layout": "list", "continue_indicator": "arrow", "hud_style": "dock",
	"button_shape": "rounded", "border_style": "thin", "panel_texture": "none",
	"typewriter_cps": 0.0, "vignette": 0.35, "grain": 0.0,
}
const DEFAULT_MOTION: Dictionary = {
	"duration_fast": 0.12, "duration_normal": 0.22, "duration_slow": 0.42, "easing": "out",
}
const LAYOUT_ENUMS: Dictionary = {
	"name_plate_style": ["side", "attached", "inline", "floating", "none"],
	"dialogue_align": ["left", "center"],
	"choice_layout": ["list", "cards", "bookmarks"],
	"continue_indicator": ["none", "arrow", "dot", "seal"],
	"hud_style": ["dock", "text", "icons"],
	"button_shape": ["rounded", "square", "pill"],
	"border_style": ["none", "thin", "double", "ornate"],
	"panel_texture": ["none", "paper", "glass"],
}
const LAYOUT_RANGES: Dictionary = {
	"dialogue_max_width": [640.0, 2400.0], "typewriter_cps": [0.0, 240.0],
	"vignette": [0.0, 1.0], "grain": [0.0, 1.0],
}
const METRIC_RANGES: Dictionary = {
	"corner_radius": [0.0, 32.0], "ui_scale": [0.8, 1.5], "dialogue_opacity": [0.3, 1.0],
	"spacing_unit": [2.0, 8.0], "border_width": [0.0, 6.0], "shadow_size": [0.0, 48.0],
	"icon_size": [12.0, 48.0],
}
const SAFE_EXTS: Array[String] = [".png", ".jpg", ".jpeg", ".webp", ".ttf", ".otf", ".ogg", ".wav", ".mp3"]

static var colors: Dictionary = {}
static var metrics: Dictionary = {}
static var layout: Dictionary = {}
static var motion: Dictionary = {}
static var is_light: bool = false
static var reduce_motion: bool = false
static var user_scale: float = 1.0
static var theme_id: String = "default_ink_dark"
static var theme_name: String = ""
static var warnings: PackedStringArray = PackedStringArray()

static var _components: Dictionary = {}
static var _assets: Dictionary = {}
static var _font_specs: Dictionary = {}
static var _icon_overrides: Dictionary = {}
static var _style_providers: Dictionary = {}
static var _style_cache: Dictionary = {}
static var _builtin_icons: Dictionary = {}
static var _icon_tex_cache: Dictionary = {}
static var _extra_icons: Dictionary = {}
static var _revision: int = 0
static var _listeners: Array[Callable] = []
static var _themes_by_id: Dictionary = {}
static var sfx_hook: Callable = Callable()
static var studio_interaction_sfx_enabled: bool = true
static var game_interaction_sfx_enabled: bool = true
static var interface_font_scale: float = 1.0
static var interface_font_family: String = ""
static var interface_font_color: String = ""
static var user_dialogue_opacity: float = -1.0
static var _asset_overrides: Dictionary = {}


## ------------------------------------------------------------------ 生命周期

static func ensure_initialized() -> void:
	if colors.is_empty():
		apply({})


static func revision() -> int:
	return _revision


static func register_theme_library(themes_by_id: Dictionary) -> void:
	_themes_by_id = themes_by_id


static func add_listener(cb: Callable) -> void:
	if not _listeners.has(cb):
		_listeners.append(cb)


static func remove_listener(cb: Callable) -> void:
	_listeners.erase(cb)


static func apply(spec: Dictionary, scale: float = -1.0, reduce: Variant = null) -> void:
	if scale > 0.0:
		user_scale = clampf(scale, 0.7, 2.2)
	if reduce != null:
		reduce_motion = bool(reduce)
	warnings = PackedStringArray()
	var resolved: Dictionary = resolve_spec(spec)
	theme_id = str(resolved.get("id", "default_ink_dark"))
	theme_name = str(resolved.get("name", theme_id))

	colors = DEFAULT_COLORS.duplicate()
	_overlay_colors(colors, resolved.get("colors", {}))
	metrics = DEFAULT_METRICS.duplicate()
	_overlay_numbers(metrics, resolved.get("metrics", {}), METRIC_RANGES, "metrics")
	if resolved.get("metrics", {}).has("font_size_body") and not resolved.get("metrics", {}).has("font_size_dialogue"):
		metrics["font_size_dialogue"] = float(resolved["metrics"]["font_size_body"])
	layout = DEFAULT_LAYOUT.duplicate()
	_overlay_layout(layout, resolved.get("layout", {}))
	motion = DEFAULT_MOTION.duplicate()
	_overlay_motion(motion, resolved.get("motion", {}))

	var appearance: String = str(resolved.get("appearance", ""))
	if appearance == "light":
		is_light = true
	elif appearance == "dark":
		is_light = false
	else:
		is_light = Color(colors["bg_primary"]).get_luminance() > 0.48
	if not resolved.get("colors", {}).has("accent_hover"):
		colors["accent_hover"] = "#" + Color(colors["accent"]).lightened(0.18).to_html(false)
	if not resolved.get("colors", {}).has("bg_elevated"):
		var base: Color = Color(colors["bg_panel"])
		colors["bg_elevated"] = "#" + (base.darkened(0.06) if is_light else base.lightened(0.07)).to_html(false)

	_components = resolved.get("components", {}) if typeof(resolved.get("components")) == TYPE_DICTIONARY else {}
	_assets = resolved.get("assets", {}) if typeof(resolved.get("assets")) == TYPE_DICTIONARY else {}
	_font_specs = resolved.get("fonts", {}).duplicate() if typeof(resolved.get("fonts")) == TYPE_DICTIONARY else {}
	if not _font_specs.has("body") and _assets.has("font_body"):
		_font_specs["body"] = _assets["font_body"]
	if not _font_specs.has("body") and _assets.has("font"):
		_font_specs["body"] = _assets["font"]
	if not _font_specs.has("title") and _assets.has("font_title"):
		_font_specs["title"] = _assets["font_title"]
	_icon_overrides = resolved.get("icons", {}) if typeof(resolved.get("icons")) == TYPE_DICTIONARY else {}
	_style_cache.clear()
	_icon_tex_cache.clear()
	_asset_overrides.clear()
	_revision += 1
	ThemeRegistry.apply_project_theme()
	broadcast()


static func shutdown() -> void:
	sfx_hook = Callable()
	_listeners.clear()
	_style_providers.clear()
	_style_cache.clear()
	_font_store.clear()
	_sys_fonts.clear()
	_icon_tex_cache.clear()
	_extra_icons.clear()
	_asset_overrides.clear()


static func broadcast() -> void:
	for cb in _listeners.duplicate():
		if cb.is_valid():
			cb.call()
		else:
			_listeners.erase(cb)
	var tree: SceneTree = Engine.get_main_loop() as SceneTree
	if tree != null:
		tree.call_group(GROUP, "refresh_theme")


## ------------------------------------------------------------------ 令牌访问

static func col(key: String, alpha: float = -1.0) -> Color:
	var c: Color = Color(interface_font_color) if key == "text_primary" and interface_font_color != "" else theme_color(key)
	if alpha >= 0.0:
		c.a = alpha
	return c


static func theme_color(key: String) -> Color:
	ensure_initialized()
	return Color.from_string(str(colors.get(key, DEFAULT_COLORS.get(key, "#FF00FF"))), Color.MAGENTA)


static func preview_backdrop(mode: String) -> Color:
	if mode == "panel":
		return theme_color("bg_panel")
	return theme_color("bg_primary" if (mode == "light") == is_light else "text_primary")


static func num(key: String) -> float:
	ensure_initialized()
	return float(metrics.get(key, DEFAULT_METRICS.get(key, 0.0)))


static func lay(key: String) -> Variant:
	ensure_initialized()
	return layout.get(key, DEFAULT_LAYOUT.get(key))


static func scale() -> float:
	ensure_initialized()
	return clampf(num("ui_scale") * user_scale, 0.7, 2.2)


static func px(value: float) -> int:
	return maxi(1, int(round(value * scale())))


static func fsize(key: String = "font_size_base") -> int:
	return maxi(11, roundi(num(key) * scale() * interface_font_scale))


static func reading_fsize(key: String) -> int:
	return maxi(11, roundi(num(key) * scale()))


static func space(units: float = 1.0) -> int:
	return maxi(0, int(round(num("spacing_unit") * units * scale())))


static func radius() -> int:
	var shape: String = str(lay("button_shape"))
	if shape == "square":
		return 0
	return int(round(num("corner_radius")))


static func dur(kind: String = "normal") -> float:
	ensure_initialized()
	if reduce_motion:
		return 0.0
	return float(motion.get("duration_" + kind, 0.2))


static func ease_type() -> Tween.EaseType:
	match str(motion.get("easing", "out")):
		"in_out":
			return Tween.EASE_IN_OUT
		"linear":
			return Tween.EASE_IN
	return Tween.EASE_OUT


static func tween_prop(node: Node, prop: String, to: Variant, kind: String = "normal") -> Tween:
	var d: float = dur(kind)
	if d <= 0.0 or not node.is_inside_tree():
		node.set(prop, to)
		return null
	var tw: Tween = node.create_tween()
	tw.set_trans(Tween.TRANS_CUBIC).set_ease(ease_type())
	tw.tween_property(node, prop, to, d)
	return tw


static func load_audio_prefs() -> void:
	var cfg: ConfigFile = ConfigFile.new()
	cfg.load(AUDIO_PREFS_PATH)
	var legacy_enabled: bool = bool(cfg.get_value("audio", "interaction_sfx", true))
	studio_interaction_sfx_enabled = bool(cfg.get_value("audio", "studio_interaction_sfx", legacy_enabled))
	game_interaction_sfx_enabled = bool(cfg.get_value("audio", "game_interaction_sfx", legacy_enabled))


static func load_font_prefs() -> void:
	var cfg: ConfigFile = ConfigFile.new()
	cfg.load(FONT_PREFS_PATH)
	interface_font_scale = clampf(float(cfg.get_value("font", "scale", 1.0)), 0.85, 1.35)
	interface_font_family = valid_font_family(cfg.get_value("font", "family", ""))
	interface_font_color = valid_font_color(cfg.get_value("font", "color", ""))


static func set_interface_font_preferences(font_scale: float, family: String, color: String) -> Error:
	var cfg: ConfigFile = ConfigFile.new()
	cfg.set_value("font", "scale", font_scale)
	cfg.set_value("font", "family", family)
	cfg.set_value("font", "color", color)
	var err: Error = cfg.save(FONT_PREFS_PATH)
	if err != OK:
		return err
	interface_font_scale = font_scale
	interface_font_family = family
	interface_font_color = color
	_style_cache.clear()
	_revision += 1
	ThemeRegistry.refresh_native_font_preferences()
	broadcast()
	return OK


static func set_interaction_sfx_preferences(studio_enabled: bool, game_enabled: bool) -> Error:
	if studio_interaction_sfx_enabled == studio_enabled and game_interaction_sfx_enabled == game_enabled:
		return OK
	var cfg: ConfigFile = ConfigFile.new()
	cfg.set_value("audio", "studio_interaction_sfx", studio_enabled)
	cfg.set_value("audio", "game_interaction_sfx", game_enabled)
	var err: Error = cfg.save(AUDIO_PREFS_PATH)
	if err == OK:
		studio_interaction_sfx_enabled = studio_enabled
		game_interaction_sfx_enabled = game_enabled
	else:
		push_warning("Could not save UI audio preferences: " + error_string(err))
	return err


static func play_sfx(kind: String) -> void:
	if sfx_hook.is_valid():
		sfx_hook.call(kind)


static func tone_color(tone: String) -> Color:
	match tone:
		"accent":
			return col("accent")
		"success":
			return col("success")
		"warning":
			return col("warning")
		"danger":
			return col("danger")
		"info":
			return col("info")
	return col("text_muted")


## ------------------------------------------------------------------ 主题解析

static func resolve_spec(spec: Dictionary) -> Dictionary:
	var chain: Array[Dictionary] = []
	var seen: Dictionary = {}
	var cursor: Dictionary = spec
	chain.append(cursor)
	seen[str(cursor.get("id", ""))] = true
	while cursor.has("extends") and str(cursor["extends"]) != "":
		var parent_id: String = str(cursor["extends"])
		if seen.has(parent_id):
			warnings.append("extends: cycle at '%s'" % parent_id)
			break
		if chain.size() > MAX_EXTENDS_DEPTH:
			warnings.append("extends: chain truncated at depth %d" % MAX_EXTENDS_DEPTH)
			break
		if not _themes_by_id.has(parent_id):
			warnings.append("extends: parent '%s' not found" % parent_id)
			break
		cursor = _themes_by_id[parent_id]
		chain.append(cursor)
		seen[parent_id] = true

	var merged: Dictionary = {}
	for i in range(chain.size() - 1, -1, -1):
		var layer: Dictionary = chain[i]
		var base_dir: String = str(layer.get("dir", ""))
		for key in layer.keys():
			var value: Variant = layer[key]
			if key in ["colors", "metrics", "layout", "motion", "fonts", "icons", "assets"]:
				if typeof(value) != TYPE_DICTIONARY:
					continue
				var section: Dictionary = (merged.get(key, {}) as Dictionary).duplicate()
				for sub_key in (value as Dictionary).keys():
					var entry: Variant = value[sub_key]
					if key in ["assets", "icons", "fonts"] and base_dir != "" and typeof(entry) == TYPE_STRING \
							and not str(entry).begins_with("builtin:") and is_safe_rel(str(entry)):
						entry = _join_dir(base_dir, str(entry))
					section[sub_key] = entry
				merged[key] = section
			elif key == "components":
				var comps: Dictionary = (merged.get("components", {}) as Dictionary).duplicate(true)
				if typeof(value) == TYPE_DICTIONARY:
					for selector in (value as Dictionary).keys():
						if typeof(value[selector]) == TYPE_DICTIONARY:
							var prop_map: Dictionary = comps.get(selector, {})
							prop_map.merge(value[selector], true)
							comps[selector] = prop_map
				merged["components"] = comps
			elif key != "extends":
				merged[key] = value
	return merged


static func is_safe_rel(rel: String) -> bool:
	if rel == "" or rel.begins_with("/") or rel.find("\\") != -1 or rel.find("..") != -1 or rel.find(":") != -1:
		return false
	return SAFE_EXTS.has("." + rel.get_extension().to_lower())


static func _join_dir(base_dir: String, rel: String) -> String:
	return base_dir.path_join(rel)


static func _overlay_colors(target: Dictionary, source: Variant) -> void:
	if typeof(source) != TYPE_DICTIONARY:
		return
	for key in (source as Dictionary).keys():
		var raw: String = str(source[key])
		if raw.begins_with("#") and (raw.length() == 7 or raw.length() == 9) and Color.html_is_valid(raw):
			target[str(key)] = raw
		else:
			warnings.append("colors.%s: invalid color '%s'" % [key, raw])


static func _overlay_numbers(target: Dictionary, source: Variant, ranges: Dictionary, label: String) -> void:
	if typeof(source) != TYPE_DICTIONARY:
		return
	for key in (source as Dictionary).keys():
		var value: Variant = source[key]
		if typeof(value) != TYPE_INT and typeof(value) != TYPE_FLOAT:
			warnings.append("%s.%s: not a number" % [label, key])
			continue
		var f: float = float(value)
		if ranges.has(key):
			f = clampf(f, ranges[key][0], ranges[key][1])
		target[str(key)] = f


static func _overlay_layout(target: Dictionary, source: Variant) -> void:
	if typeof(source) != TYPE_DICTIONARY:
		return
	for key in (source as Dictionary).keys():
		var value: Variant = source[key]
		if LAYOUT_ENUMS.has(key):
			if LAYOUT_ENUMS[key].has(str(value)):
				target[str(key)] = str(value)
			else:
				warnings.append("layout.%s: unknown value '%s'" % [key, str(value)])
		elif LAYOUT_RANGES.has(key):
			if typeof(value) == TYPE_INT or typeof(value) == TYPE_FLOAT:
				target[str(key)] = clampf(float(value), LAYOUT_RANGES[key][0], LAYOUT_RANGES[key][1])
		else:
			warnings.append("layout.%s: unknown token" % key)


static func _overlay_motion(target: Dictionary, source: Variant) -> void:
	if typeof(source) != TYPE_DICTIONARY:
		return
	for key in (source as Dictionary).keys():
		var value: Variant = source[key]
		if key == "easing":
			if ["out", "in_out", "linear"].has(str(value)):
				target["easing"] = str(value)
		elif typeof(value) == TYPE_INT or typeof(value) == TYPE_FLOAT:
			target[str(key)] = clampf(float(value), 0.0, 4.0)


## ------------------------------------------------------------------ 文本助手

static func label(text: String, color_key: String = "text_primary", size_key: String = "font_size_base",
		bold: bool = false, role: String = "body") -> Label:
	return UILabel.new(text, color_key, size_key, bold, role)


static func style_label(lbl: Label, color_key: String = "text_primary", size_key: String = "font_size_base",
		bold: bool = false, role: String = "body") -> void:
	lbl.add_theme_font_override("font", font(role, bold))
	lbl.add_theme_font_size_override("font_size", fsize(size_key))
	lbl.add_theme_color_override("font_color", col(color_key))


## ------------------------------------------------------------------ 字体

static var _font_store: Dictionary = {}


static func font(role: String = "body", bold: bool = false) -> Font:
	# Keep the monospace role for code and aligned data.
	return reading_font(role, bold, "" if role == "mono" else interface_font_family)


static func reading_font(role: String, bold: bool, family: String) -> Font:
	ensure_initialized()
	var spec: String
	if family in ["sans", "serif"]:
		spec = "builtin:" + family
	elif SYSTEM_FONT_NAMES.has(family):
		spec = "system:" + family
	else:
		spec = str(_font_specs.get(role, ""))
		if spec == "" and role == "name":
			spec = str(_font_specs.get("title", ""))
	if spec == "":
		spec = "builtin:serif" if role in ["title", "name"] else "builtin:sans"
	var store_key: String = "%s|%s" % [spec, str(bold)]
	if _font_store.has(store_key):
		return _font_store[store_key]
	var out: Font = null
	if spec.begins_with("builtin:"):
		out = _builtin_font(spec.trim_prefix("builtin:"), bold)
	elif spec.begins_with("system:"):
		var sys: SystemFont = SystemFont.new()
		sys.font_names = PackedStringArray(SYSTEM_FONT_NAMES[family])
		sys.font_weight = 700 if bold else 400
		sys.fallbacks = [_builtin_font("serif" if family == "kaiti" else "sans", bold)]
		out = sys
	else:
		out = _load_file_font(spec)
		if out == null:
			warnings.append("fonts.%s: cannot load '%s'" % [role, spec])
			out = _builtin_font("serif" if role in ["title", "name"] else "sans", bold)
	_font_store[store_key] = out
	return out


static func valid_font_family(value: Variant) -> String:
	var family: String = str(value)
	if not FONT_FAMILIES.has(family):
		return ""
	if SYSTEM_FONT_NAMES.has(family):
		var installed: PackedStringArray = OS.get_system_fonts()
		for font_name in SYSTEM_FONT_NAMES[family]:
			if installed.has(font_name):
				return family
		return ""
	return family


static func valid_font_color(value: Variant) -> String:
	var color: String = str(value)
	return color if color.length() == 7 and color.begins_with("#") and Color.html_is_valid(color) else ""


static var _sys_fonts: Dictionary = {}


static func _system_font(kind: String) -> SystemFont:
	if _sys_fonts.has(kind):
		return _sys_fonts[kind]
	var sys: SystemFont = SystemFont.new()
	sys.font_names = PackedStringArray(
		["Songti SC", "STZhongsong", "SimSun", "Microsoft YaHei UI"] if kind == "serif"
		else ["Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", "SimHei"]
	)
	_sys_fonts[kind] = sys
	return sys


static func _builtin_font(kind: String, bold: bool) -> Font:
	var weight: String = "bold" if bold else "regular"
	var path: String = "res://fonts/n2s_%s_%s.ttf" % [kind, weight]
	var sys: SystemFont = _system_font(kind)
	if not ResourceLoader.exists(path):
		return sys
	var base: Font = load(path) as Font
	if base == null:
		return sys
	var variation: FontVariation = FontVariation.new()
	variation.base_font = base
	variation.fallbacks = [sys]
	return variation


static func _load_file_font(path: String) -> Font:
	var full: String = path
	if not FileAccess.file_exists(full):
		return null
	var ff: FontFile = FontFile.new()
	if ff.load_dynamic_font(full) != OK:
		return null
	var wrapped: FontVariation = FontVariation.new()
	wrapped.base_font = ff
	wrapped.fallbacks = [_builtin_font("sans", false)]
	return wrapped


## ------------------------------------------------------------------ 贴图与图标

static func asset_texture(key: String) -> Texture2D:
	if _asset_overrides.has(key):
		return _asset_overrides[key]
	var path: String = str(_assets.get(key, ""))
	return load_external_texture(path)


static func load_external_texture(path: String) -> Texture2D:
	if path == "":
		return null
	var cache_key: String = "asset:" + path
	if _icon_tex_cache.has(cache_key):
		return _icon_tex_cache[cache_key]
	var tex: Texture2D = null
	if path.begins_with("res://"):
		tex = load(path) as Texture2D if ResourceLoader.exists(path) else null
	elif FileAccess.file_exists(path):
		var img: Image = Image.load_from_file(path)
		if img != null and not img.is_empty():
			tex = ImageTexture.create_from_image(img)
	_icon_tex_cache[cache_key] = tex
	return tex


static func has_asset(key: String) -> bool:
	return _asset_overrides.has(key) or str(_assets.get(key, "")) != ""


static func set_asset_override(key: String, tex: Texture2D) -> void:
	if tex == null:
		_asset_overrides.erase(key)
	else:
		_asset_overrides[key] = tex
	_style_cache.clear()


static func _load_builtin_icons() -> void:
	if not _builtin_icons.is_empty():
		return
	var path: String = "res://ui/icons/icons.json"
	if not FileAccess.file_exists(path):
		return
	var parsed: Variant = JSON.parse_string(FileAccess.get_file_as_string(path))
	if typeof(parsed) == TYPE_DICTIONARY and typeof(parsed.get("icons")) == TYPE_DICTIONARY:
		_builtin_icons = parsed["icons"]


static func has_icon(name: String) -> bool:
	_load_builtin_icons()
	return _extra_icons.has(name) or _icon_overrides.has(name) or _builtin_icons.has(name)


static func register_icon(name: String, tex: Texture2D) -> void:
	_extra_icons[name] = tex
	_icon_tex_cache.clear()


static func icon(name: String, tint: Color = Color.WHITE, size: int = -1) -> Texture2D:
	_load_builtin_icons()
	var target: int = size if size > 0 else px(num("icon_size"))
	var cache_key: String = "%s|%d|%s" % [name, target, tint.to_html()]
	if _icon_tex_cache.has(cache_key):
		return _icon_tex_cache[cache_key]
	var tex: Texture2D = null
	if _extra_icons.has(name):
		tex = _extra_icons[name]
	elif _icon_overrides.has(name):
		var img: Image = Image.load_from_file(str(_icon_overrides[name]))
		if img != null and not img.is_empty():
			img.resize(target * 2, target * 2, Image.INTERPOLATE_LANCZOS)
			tex = _tint_image(img, tint)
	elif _builtin_icons.has(name):
		tex = _rasterize_svg(str(_builtin_icons[name]), tint, target * 2)
	_icon_tex_cache[cache_key] = tex
	return tex


static func _rasterize_svg(body: String, tint: Color, size_px: int) -> Texture2D:
	var svg: String = (
		'<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 24 24" '
		+ 'fill="none" stroke="#%s" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">%s</svg>'
	) % [size_px, size_px, tint.to_html(false), body]
	var img: Image = Image.new()
	if img.load_svg_from_string(svg) != OK or img.is_empty():
		return null
	img.generate_mipmaps()
	var tex: ImageTexture = ImageTexture.create_from_image(img)
	return tex


static func _tint_image(img: Image, tint: Color) -> Texture2D:
	img.convert(Image.FORMAT_RGBA8)
	for y in range(img.get_height()):
		for x in range(img.get_width()):
			var px_col: Color = img.get_pixel(x, y)
			img.set_pixel(x, y, Color(tint.r, tint.g, tint.b, px_col.a * tint.a))
	return ImageTexture.create_from_image(img)


## ------------------------------------------------------------------ 样式选择器

static func register_style_provider(provider_id: String, fn: Callable) -> void:
	_style_providers[provider_id] = fn
	_style_cache.clear()


static func unregister_style_provider(provider_id: String) -> void:
	_style_providers.erase(provider_id)
	_style_cache.clear()


static func style(selector: String) -> StyleBox:
	ensure_initialized()
	var key: String = "%d|%s" % [_revision, selector]
	if _style_cache.has(key):
		return _style_cache[key]
	var props: Dictionary = _recipe(selector)
	var overrides: Dictionary = _lookup_overrides(selector)
	props.merge(overrides, true)
	for pid in _style_providers.keys():
		var fn: Callable = _style_providers[pid]
		if fn.is_valid():
			var extra: Variant = fn.call(selector, props.duplicate())
			if typeof(extra) == TYPE_DICTIONARY:
				props.merge(extra, true)
	var box: StyleBox = _build_box(props)
	_style_cache[key] = box
	return box


static func style_with(selector: String, extra: Dictionary) -> StyleBox:
	ensure_initialized()
	var key: String = "%d|%s|%s" % [_revision, selector, str(extra)]
	if _style_cache.has(key):
		return _style_cache[key]
	var props: Dictionary = style_props(selector)
	props.merge(extra, true)
	var box: StyleBox = _build_box(props)
	if _style_cache.size() > 400:
		_style_cache.clear()
	_style_cache[key] = box
	return box


static func style_props(selector: String) -> Dictionary:
	ensure_initialized()
	var props: Dictionary = _recipe(selector)
	props.merge(_lookup_overrides(selector), true)
	return props


static func has_component_override(selector: String) -> bool:
	return not _lookup_overrides(selector).is_empty()


static func text_color(selector: String) -> Color:
	var props: Dictionary = style_props(selector)
	return _as_color(props.get("text"), col("text_primary"))


static func dialogue_text_color(custom: String) -> Color:
	var fallback: Color = theme_color("text_primary")
	return Color.from_string(custom, _as_color(_lookup_overrides("dialogue").get("text"), fallback))


static func _lookup_overrides(selector: String) -> Dictionary:
	var order: Array[String] = _fallback_chain(selector)
	var merged: Dictionary = {}
	for i in range(order.size() - 1, -1, -1):
		if _components.has(order[i]) and typeof(_components[order[i]]) == TYPE_DICTIONARY:
			merged.merge(_components[order[i]], true)
	return merged


static func _fallback_chain(selector: String) -> Array[String]:
	var out: Array[String] = [selector]
	var state: String = ""
	var head: String = selector
	if selector.contains(":"):
		state = selector.get_slice(":", 1)
		head = selector.get_slice(":", 0)
		out.append(head)
	if head.contains("."):
		var comp: String = head.get_slice(".", 0)
		var variant: String = head.get_slice(".", 1)
		if comp == "button" and variant != "secondary":
			out.append("button.secondary" + (":" + state if state != "" else ""))
			out.append("button.secondary")
		out.append(comp + (":" + state if state != "" else ""))
		out.append(comp)
	return out


static func _alpha(c: Color, a: float) -> Color:
	return Color(c.r, c.g, c.b, a)


static func _recipe(selector: String) -> Dictionary:
	var state: String = selector.get_slice(":", 1) if selector.contains(":") else ""
	var head: String = selector.get_slice(":", 0)
	var comp: String = head.get_slice(".", 0)
	var variant: String = head.get_slice(".", 1) if head.contains(".") else ""
	var accent: Color = col("accent")
	var border: Color = col("border")
	var panel: Color = col("bg_panel")
	var elevated: Color = col("bg_elevated")
	var bw: float = num("border_width")
	var rad: float = float(radius())
	var pad_h: float = float(space(4))
	var pad_v: float = float(space(2.2))
	var shadow_col: Color = col("shadow")
	if str(lay("border_style")) == "none":
		bw = 0.0
	var props: Dictionary = {
		"bg": panel, "border": border, "border_width": bw, "radius": rad,
		"pad_h": pad_h, "pad_v": pad_v, "shadow": _alpha(shadow_col, 0.0), "shadow_size": 0.0,
		"text": col("text_primary"),
	}
	match comp:
		"button":
			props["pad_h"] = float(space(5))
			props["pad_v"] = float(space(2.4))
			if str(lay("button_shape")) == "pill":
				props["radius"] = 999.0
			match variant:
				"primary":
					props["bg"] = panel.lerp(accent, 0.10) if is_light else _alpha(accent, 0.22)
					props["border"] = accent
					props["border_width"] = maxf(bw, 1.0)
					props["text"] = accent if is_light else col("accent_hover")
					if state == "hover":
						props["bg"] = panel.lerp(accent, 0.18) if is_light else _alpha(accent, 0.36)
					elif state == "pressed":
						props["bg"] = panel.lerp(accent, 0.23) if is_light else _alpha(accent, 0.5)
					elif state == "disabled":
						props["bg"] = elevated if is_light else _alpha(accent, 0.08)
						props["border"] = _alpha(accent, 0.3)
						props["text"] = col("text_muted")
				"ghost":
					props["bg"] = Color(0, 0, 0, 0)
					props["border"] = Color(0, 0, 0, 0)
					props["border_width"] = 0.0
					props["text"] = col("text_muted")
					if state == "hover":
						props["bg"] = _alpha(col("text_primary"), 0.07)
						props["text"] = col("text_primary")
					elif state == "pressed":
						props["bg"] = _alpha(col("text_primary"), 0.12)
				"danger":
					var dg: Color = col("danger")
					props["bg"] = panel.lerp(dg, 0.08) if is_light else _alpha(dg, 0.16)
					props["border"] = _alpha(dg, 0.7)
					props["text"] = dg
					if state == "hover":
						props["bg"] = panel.lerp(dg, 0.12) if is_light else _alpha(dg, 0.3)
					elif state == "pressed":
						props["bg"] = panel.lerp(dg, 0.18) if is_light else _alpha(dg, 0.42)
				"icon":
					props["bg"] = Color(0, 0, 0, 0)
					props["border"] = Color(0, 0, 0, 0)
					props["border_width"] = 0.0
					props["pad_h"] = float(space(2))
					props["pad_v"] = float(space(2))
					props["text"] = col("text_muted")
					if state == "hover":
						props["bg"] = _alpha(col("text_primary"), 0.09)
						props["text"] = col("text_primary")
				"link":
					props["bg"] = Color(0, 0, 0, 0)
					props["border"] = Color(0, 0, 0, 0)
					props["border_width"] = 0.0
					props["text"] = col("info")
					if state == "hover":
						props["text"] = col("accent_hover")
				_:
					props["bg"] = elevated
					props["text"] = col("text_primary")
					if state == "hover":
						props["bg"] = elevated.lightened(0.07) if not is_light else elevated.darkened(0.05)
						props["border"] = _alpha(accent, 0.7)
					elif state == "pressed":
						props["bg"] = elevated.darkened(0.08)
						props["border"] = accent
					elif state == "disabled":
						props["bg"] = _alpha(elevated, 0.5)
						props["border"] = _alpha(border, 0.4)
						props["text"] = col("text_muted")
		"panel":
			match variant:
				"elevated":
					props["bg"] = elevated
					props["shadow"] = _alpha(shadow_col, 0.5)
					props["shadow_size"] = num("shadow_size")
				"inset":
					props["bg"] = _alpha(col("bg_primary"), 0.6 if not is_light else 0.5)
					props["border"] = _alpha(border, 0.6)
				"plain":
					props["bg"] = Color(0, 0, 0, 0)
					props["border_width"] = 0.0
				_:
					props["bg"] = panel
					props["pad_h"] = float(space(5))
					props["pad_v"] = float(space(4))
		"modal":
			props["bg"] = panel
			props["border"] = _alpha(accent, 0.55)
			props["border_width"] = maxf(bw, 1.0)
			props["radius"] = rad + 4.0
			props["pad_h"] = float(space(7))
			props["pad_v"] = float(space(6))
			props["shadow"] = _alpha(shadow_col, 0.7)
			props["shadow_size"] = num("shadow_size") * 2.2
		"chip":
			var tone: Color = tone_color(variant if variant != "" else "neutral")
			props["bg"] = panel.lerp(tone, 0.09) if is_light else _alpha(tone, 0.16)
			props["border"] = _alpha(tone, 0.55)
			props["text"] = tone if variant != "" and variant != "neutral" else col("text_muted")
			props["pad_h"] = float(space(2.5))
			props["pad_v"] = float(space(0.6))
			props["radius"] = 999.0
		"input":
			props["bg"] = _alpha(col("bg_primary"), 0.85)
			props["pad_h"] = float(space(3))
			props["pad_v"] = float(space(2))
			if state == "focus":
				props["border"] = accent
				props["border_width"] = maxf(bw, 1.0) + 1.0
		"segment":
			props["bg"] = _alpha(col("bg_primary"), 0.6)
			props["pad_h"] = float(space(4))
			props["pad_v"] = float(space(1.6))
			if state == "selected":
				props["bg"] = panel.lerp(accent, 0.16) if is_light else _alpha(accent, 0.24)
				props["border"] = accent
				props["text"] = accent if is_light else col("accent_hover")
			elif state == "hover":
				props["bg"] = panel.lerp(accent, 0.09) if is_light else _alpha(col("text_primary"), 0.08)
		"dialogue":
			var op: float = user_dialogue_opacity if user_dialogue_opacity >= 0.3 else num("dialogue_opacity")
			var dbg: Color = col("dialogue_bg")
			props["bg"] = Color(dbg.r, dbg.g, dbg.b, clampf(op, 0.3, 1.0))
			props["border"] = _alpha(accent, 0.44)
			props["border_width"] = maxf(bw, 1.0) if str(lay("border_style")) != "none" else 0.0
			props["radius"] = 0.0 if str(lay("button_shape")) == "square" else rad + 18.0
			props["pad_h"] = float(space(10))
			props["pad_v"] = float(space(3))
			props["shadow"] = _alpha(shadow_col, 0.55)
			props["shadow_size"] = num("shadow_size") * 1.4
			props["texture"] = "dialogue_box"
			props["texture_margin"] = 16.0
		"mood":
			props["bg"] = _alpha(Color("#FFF6E8").lerp(accent, 0.09), 0.98)
			props["border"] = _alpha(accent.darkened(0.40), 0.70)
			props["radius"] = 999.0
			props["pad_h"] = float(px(9.0))
			props["pad_v"] = float(px(9.0))
			props["shadow"] = _alpha(shadow_col, 0.34)
			props["shadow_size"] = float(px(7.0))
			props["texture"] = "mood_bubble"
			props["texture_margin"] = 16.0
		"map":
			var ink := Color("#283E39")
			var paper := Color("#FBF4E5").lerp(accent, 0.05)
			var brass := Color("#CBAB73").lerp(accent, 0.3)
			props["pad_h"] = float(space(2.5))
			props["pad_v"] = float(space(1.35))
			props["radius"] = minf(rad, float(px(8)))
			props["bg"] = _alpha(panel, 0.94)
			props["border"] = _alpha(border, 0.66)
			match variant:
				"backdrop":
					props["bg"] = col("bg_primary")
					props["border_width"] = 0.0
					props["radius"] = 0.0
				"frame":
					props["bg"] = col("border")
					props["shadow"] = _alpha(shadow_col, 0.36)
					props["shadow_size"] = float(px(10))
				"place", "region", "landmark":
					var plaque := ink.lerp(panel, 0.16)
					if variant == "place":
						plaque = plaque.lerp(paper, 0.13)
					props["bg"] = plaque.lightened(0.10) if state == "hover" else plaque
					props["text"] = paper
					props["border"] = brass if variant != "place" else plaque.lightened(0.27)
					props["border_width"] = maxf(bw, 1.0)
					props["radius"] = minf(rad, float(px(6)))
					props["shadow"] = _alpha(shadow_col, 0.38)
					props["shadow_size"] = float(px(4))
				"visit", "done":
					props["bg"] = paper.lerp(ink, 0.15) if variant == "done" else paper
					if state == "hover":
						props["bg"] = paper.lightened(0.4)
					elif state == "pressed":
						props["bg"] = paper.lerp(brass, 0.18)
					props["text"] = ink
					props["border"] = brass.darkened(0.10)
					props["border_width"] = 1.0
					props["radius"] = minf(rad + px(2), float(px(11)))
					props["shadow"] = _alpha(shadow_col, 0.34)
					props["shadow_size"] = float(px(5))
				"portrait":
					props["bg"] = paper.lerp(brass, 0.32)
					props["text"] = ink
					props["border"] = brass.darkened(0.14)
					props["border_width"] = 1.0
					props["radius"] = 999.0
					props["pad_h"] = 0.0
					props["pad_v"] = 0.0
				"notice":
					props["bg"] = accent
					props["border_width"] = 0.0
					props["radius"] = 999.0
					props["pad_h"] = 0.0
					props["pad_v"] = 0.0
					props["text"] = Color("#161219") if accent.get_luminance() > 0.38 else Color.WHITE
				"nav", "exit":
					if state == "hover" or state == "pressed":
						props["bg"] = elevated
						props["border"] = accent
		"nameplate":
			props["bg"] = _alpha(elevated, 0.97)
			props["border"] = _alpha(accent, 0.85)
			props["border_width"] = maxf(bw, 1.0)
			props["radius"] = 0.0 if str(lay("button_shape")) == "square" else rad + 5.0
			props["pad_h"] = float(space(6))
			props["pad_v"] = float(space(1.6))
			props["shadow"] = _alpha(shadow_col, 0.5)
			props["shadow_size"] = num("shadow_size") * 0.6
			props["texture"] = "name_plate"
			props["texture_margin"] = 12.0
			if str(lay("button_shape")) == "pill":
				props["radius"] = 999.0
		"choice":
			var tone := col("info") if variant == "derived" else accent
			props["bg"] = _alpha(col("bg_panel"), 0.94)
			props["border"] = _alpha(accent, 0.5)
			props["border_width"] = maxf(bw, 1.0)
			props["pad_h"] = float(space(6))
			props["pad_v"] = float(space(3.2))
			props["shadow"] = _alpha(shadow_col, 0.4)
			props["shadow_size"] = num("shadow_size") * 0.7
			props["texture"] = "choice_button"
			props["texture_margin"] = 14.0
			if str(lay("button_shape")) == "pill":
				props["radius"] = 999.0
			if state in ["hover", "pressed"]:
				# 选项直接盖在场景上，浅色纸面须承托墨色文字。
				props["bg"] = panel.lerp(tone, 0.16 if state == "pressed" else 0.09) if is_light else _alpha(accent, 0.2)
				props["text"] = tone if is_light or state == "pressed" else col("text_primary")
				props["border"] = tone
				props["border_width"] = maxf(bw, 1.0) + 1.0
			elif state == "disabled":
				props["bg"] = elevated if is_light else _alpha(panel, 0.5)
				props["border"] = _alpha(border, 0.4)
				props["shadow"] = _alpha(shadow_col, 0.0)
				props["text"] = col("text_muted")
			if str(lay("choice_layout")) == "bookmarks":
				props["bw_left"] = 10.0 if state in ["hover", "pressed"] else 6.0
				props["radius"] = minf(float(props["radius"]), 6.0)
			if variant == "derived" and state == "":
				props["border"] = _alpha(tone, 0.55)
		"loccard":
			props["bg"] = _alpha(col("bg_panel"), 0.9)
			props["border"] = _alpha(accent, 0.55)
			props["bw_left"] = 4.0
			props["radius"] = minf(rad, 6.0)
			props["pad_h"] = float(space(5))
			props["pad_v"] = float(space(2.4))
			props["shadow"] = _alpha(shadow_col, 0.5)
			props["shadow_size"] = num("shadow_size") * 0.7
		"narration":
			props["bg"] = _alpha(panel, 0.94)
			props["border"] = _alpha(accent, 0.55)
			props["radius"] = rad + 4.0
			props["pad_h"] = float(space(12))
			props["pad_v"] = float(space(9))
			props["shadow"] = _alpha(shadow_col, 0.7)
			props["shadow_size"] = num("shadow_size") * 2.0
			match str(lay("border_style")):
				"none":
					props["bg"] = Color(0, 0, 0, 0)
					props["shadow"] = _alpha(shadow_col, 0.0)
					props["shadow_size"] = 0.0
				"ornate":
					props["border_width"] = maxf(bw, 1.0) + 1.0
		"badge":
			props["pad_h"] = float(space(3))
			props["pad_v"] = float(space(1))
			match variant:
				"text":
					props["bg"] = Color(0, 0, 0, 0)
					props["border_width"] = 0.0
					props["bw_bottom"] = 2.0
					props["border"] = _alpha(accent, 0.8)
					props["radius"] = 0.0
					props["pad_h"] = float(space(1))
				"glass":
					props["bg"] = _alpha(panel, 0.55)
					props["border_width"] = 0.0
					props["radius"] = 999.0
					props["pad_h"] = float(space(3))
		"toast":
			props["bg"] = elevated
			props["border"] = _alpha(accent, 0.6)
			props["shadow"] = _alpha(shadow_col, 0.6)
			props["shadow_size"] = num("shadow_size")
			props["pad_h"] = float(space(5))
			props["pad_v"] = float(space(3))
		"focus":
			props["bg"] = Color(0, 0, 0, 0)
			props["border"] = accent
			props["border_width"] = 2.0
	if is_light:
		var shadow: Color = props["shadow"]
		props["shadow"] = Color(shadow, shadow.a * shadow_col.a)
	return props


static func _build_box(props: Dictionary) -> StyleBox:
	var tex_key: String = str(props.get("texture", ""))
	var tex: Texture2D = asset_texture(tex_key) if tex_key != "" else null
	if tex != null:
		var sbt: StyleBoxTexture = StyleBoxTexture.new()
		sbt.texture = tex
		var margin: float = float(props.get("texture_margin", 14.0))
		for side in [SIDE_LEFT, SIDE_TOP, SIDE_RIGHT, SIDE_BOTTOM]:
			sbt.set_texture_margin(side, margin)
		sbt.content_margin_left = float(props.get("pad_h", 16.0))
		sbt.content_margin_right = float(props.get("pad_h", 16.0))
		sbt.content_margin_top = float(props.get("pad_v", 10.0))
		sbt.content_margin_bottom = float(props.get("pad_v", 10.0))
		return sbt
	var sb: StyleBoxFlat = StyleBoxFlat.new()
	sb.bg_color = _as_color(props.get("bg"), Color(0, 0, 0, 0))
	sb.border_color = _as_color(props.get("border"), Color(0, 0, 0, 0))
	var bw: int = int(round(float(props.get("border_width", 1.0)) * clampf(scale(), 1.0, 1.5)))
	sb.set_border_width_all(bw)
	if str(lay("border_style")) == "double" and bw > 0:
		sb.border_width_bottom = bw + 2
	if props.has("bw_left"):
		sb.border_width_left = int(props["bw_left"])
	if props.has("bw_right"):
		sb.border_width_right = int(props["bw_right"])
	if props.has("bw_top"):
		sb.border_width_top = int(props["bw_top"])
	if props.has("bw_bottom"):
		sb.border_width_bottom = int(props["bw_bottom"])
	var rad: int = int(round(float(props.get("radius", 8.0))))
	sb.set_corner_radius_all(rad)
	sb.content_margin_left = float(props.get("pad_h", 16.0))
	sb.content_margin_right = float(props.get("pad_h", 16.0))
	sb.content_margin_top = float(props.get("pad_v", 10.0))
	sb.content_margin_bottom = float(props.get("pad_v", 10.0))
	var shadow_size: float = float(props.get("shadow_size", 0.0))
	if shadow_size > 0.5:
		sb.shadow_color = _as_color(props.get("shadow"), Color(0, 0, 0, 0.4))
		sb.shadow_size = int(shadow_size)
		sb.shadow_offset = Vector2(0, 3)
	sb.anti_aliasing = true
	return sb


static func _as_color(value: Variant, fallback: Color) -> Color:
	if typeof(value) == TYPE_COLOR:
		return value
	if typeof(value) == TYPE_STRING:
		return Color.from_string(str(value), fallback)
	return fallback
