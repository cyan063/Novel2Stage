class_name ModManagerModal
extends UIModal
## 模组、皮肤与扩展管理中心：作品数据 Mod（排序/启停/热重载）、功能插件与特效、舞台界面主题（预览卡）。

signal theme_switch_requested(theme_spec: Dictionary)
signal reload_mods_requested()

const ModOverlayScript = preload("res://scripts/core/mod_overlay.gd")

var _tabs: UISegmented
var _pages: Array[Control] = []
var _themes_box: VBoxContainer
var _mods_box: VBoxContainer
var _addons_box: VBoxContainer

var _pkg: Dictionary = {}
var _plugin_host: Node = null
var _audio_ref: Node = null
var _mods_working: Array[Dictionary] = []


func _init() -> void:
	super._init("模组与扩展", "管理作品 Mod、功能插件与舞台界面主题", "puzzle", Vector2(1180, 700))
	_build_ui()


func bind_audio(a: Node) -> void:
	_audio_ref = a


func _build_ui() -> void:
	_tabs = UISegmented.new([
		{"id": "themes", "label": "界面主题", "icon": "palette"},
		{"id": "mods", "label": "作品 Mod", "icon": "package"},
		{"id": "addons", "label": "插件与特效", "icon": "puzzle"},
	], 0)
	_tabs.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
	_tabs.selected.connect(func(_id: String, idx: int) -> void: _show_page(idx))
	body.add_child(_tabs)

	_themes_box = _make_page()
	_mods_box = _make_page()
	_addons_box = _make_page()
	_show_page(0)


func _make_page() -> VBoxContainer:
	var sc: ScrollContainer = ScrollContainer.new()
	sc.size_flags_vertical = Control.SIZE_EXPAND_FILL
	sc.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	body.add_child(sc)
	_pages.append(sc)
	var box: VBoxContainer = VBoxContainer.new()
	box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	box.add_theme_constant_override("separation", UITheme.space(3))
	sc.add_child(box)
	return box


func _show_page(idx: int) -> void:
	for i in range(_pages.size()):
		_pages[i].visible = (i == idx)


func open_manager(pkg: Dictionary, plugin_host: Node) -> void:
	_pkg = pkg
	_plugin_host = plugin_host
	_mods_working.clear()
	for m in pkg.get("discovered_mods", []):
		if typeof(m) == TYPE_DICTIONARY:
			_mods_working.append((m as Dictionary).duplicate(true))
	refresh_all()
	open()


func refresh_all() -> void:
	_rebuild_themes_tab()
	_rebuild_mods_tab()
	_rebuild_addons_tab()


func _card(accent_bar: bool = false) -> UIPanel:
	var card: UIPanel = UIPanel.new("card")
	card.extra = func() -> Dictionary:
		return {
			"bw_left": 4 if accent_bar else 1, "border": UITheme.col("accent", 0.6) if accent_bar else UITheme.col("border"),
			"pad_h": float(UITheme.space(4)), "pad_v": float(UITheme.space(3)),
		}
	return card


func _hint(text: String) -> Label:
	var lbl: Label = UITheme.label(text, "text_muted", "font_size_hud")
	lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	return lbl


## ------------------------------------------------------------ 主题

func _swatch(spec: Dictionary) -> Control:
	var strip: HBoxContainer = HBoxContainer.new()
	strip.add_theme_constant_override("separation", 0)
	var colors: Dictionary = spec.get("colors", {}) if typeof(spec.get("colors")) == TYPE_DICTIONARY else {}
	var resolved: Dictionary = UITheme.resolve_spec(spec)
	var res_colors: Dictionary = resolved.get("colors", colors)
	for key in ["bg_primary", "bg_panel", "bg_elevated", "accent", "text_primary"]:
		var raw: String = str(res_colors.get(key, UITheme.DEFAULT_COLORS.get(key, "#808080")))
		var chip: ColorRect = ColorRect.new()
		chip.color = Color.from_string(raw, Color.GRAY)
		chip.custom_minimum_size = Vector2(UITheme.px(34), UITheme.px(34))
		strip.add_child(chip)
	return strip


func _theme_preview_texture(spec: Dictionary) -> Texture2D:
	var resolved: Dictionary = UITheme.resolve_spec(spec)
	var assets: Variant = resolved.get("assets", {})
	if typeof(assets) != TYPE_DICTIONARY:
		return null
	return UITheme.load_external_texture(str((assets as Dictionary).get("preview", "")))


func _rebuild_themes_tab() -> void:
	for ch in _themes_box.get_children():
		ch.queue_free()
	if _plugin_host == null:
		return
	_themes_box.add_child(_hint("主题只影响界面外观，不改变剧情。社区主题放入 plugins/themes/ 后重启即可出现在这里。"))
	var ids: Array = _plugin_host.themes_by_id.keys()
	ids.sort()
	for tid in ids:
		var spec: Dictionary = _plugin_host.themes_by_id[tid]
		var is_current: bool = (str(tid) == UITheme.theme_id)
		var card: UIPanel = _card(is_current)
		var hb: HBoxContainer = HBoxContainer.new()
		hb.add_theme_constant_override("separation", UITheme.space(4))
		card.add_child(hb)

		var preview_tex: Texture2D = _theme_preview_texture(spec)
		if preview_tex != null:
			var preview_rect: TextureRect = TextureRect.new()
			preview_rect.texture = preview_tex
			preview_rect.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
			preview_rect.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_COVERED
			preview_rect.custom_minimum_size = Vector2(UITheme.px(192), UITheme.px(108))
			preview_rect.size_flags_vertical = Control.SIZE_SHRINK_CENTER
			hb.add_child(preview_rect)

		var left: VBoxContainer = VBoxContainer.new()
		left.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		left.add_theme_constant_override("separation", UITheme.space(1))
		hb.add_child(left)

		var title_row: HBoxContainer = HBoxContainer.new()
		title_row.add_theme_constant_override("separation", UITheme.space(2))
		title_row.add_child(UITheme.label(str(spec.get("name", tid)), "text_primary", "font_size_base", true, "title"))
		if is_current:
			title_row.add_child(UIChip.new("使用中", "accent", "check"))
		if bool(spec.get("builtin", str(tid) == "default_ink_dark")):
			title_row.add_child(UIChip.new("内置", "neutral"))
		var parent_id: String = str(spec.get("extends", "")) if spec.get("extends") != null else ""
		if parent_id != "":
			title_row.add_child(UIChip.new("继承 " + parent_id, "info", "layers"))
		left.add_child(title_row)

		var desc: String = str(spec.get("description", ""))
		if desc != "":
			var dl: Label = _hint(desc)
			left.add_child(dl)
		var meta: PackedStringArray = PackedStringArray()
		if str(spec.get("author", "")) != "":
			meta.append("作者 " + str(spec.get("author", "")))
		if str(spec.get("version", "")) != "":
			meta.append("v" + str(spec.get("version", "")))
		if str(spec.get("license", "")) != "":
			meta.append(str(spec.get("license", "")))
		meta.append("id: " + str(tid))
		left.add_child(UITheme.label("  ·  ".join(meta), "text_muted", "font_size_hud"))

		var right: VBoxContainer = VBoxContainer.new()
		right.add_theme_constant_override("separation", UITheme.space(2))
		right.alignment = BoxContainer.ALIGNMENT_CENTER
		right.add_child(_swatch(spec))
		var apply_b: UIButton = UIButton.new("已启用" if is_current else "应用", "secondary" if is_current else "primary", "check" if is_current else "palette")
		apply_b.disabled = is_current
		apply_b.pressed.connect(func() -> void:
			theme_switch_requested.emit(spec)
			refresh_all()
		)
		right.add_child(apply_b)
		hb.add_child(right)
		_themes_box.add_child(card)


## ------------------------------------------------------------ Mod

func _rebuild_mods_tab() -> void:
	for ch in _mods_box.get_children():
		ch.queue_free()
	var bar: HBoxContainer = HBoxContainer.new()
	var hint: Label = _hint("下方靠后的模组优先级更高，会覆盖上方同名的立绘、语音与场景。调整后点击右侧按钮热重载。")
	hint.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	bar.add_child(hint)
	var apply_b: UIButton = UIButton.new("保存并热重载", "primary", "refresh-cw")
	apply_b.pressed.connect(_save_and_reload_mods)
	bar.add_child(apply_b)
	_mods_box.add_child(bar)

	if _mods_working.is_empty():
		_mods_box.add_child(UIEmptyState.new("package", "当前作品没有外部 Mod", "将 Mod 解压到作品同级的 mods/ 目录，重新打开后即可在此排序与启停。"))
		return

	for i in range(_mods_working.size()):
		var idx: int = i
		var m: Dictionary = _mods_working[idx]
		var enabled: bool = bool(m.get("enabled", true))
		var card: UIPanel = _card(enabled)
		var hb: HBoxContainer = HBoxContainer.new()
		hb.add_theme_constant_override("separation", UITheme.space(4))
		card.add_child(hb)

		var tog: UIToggle = UIToggle.new(enabled)
		tog.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		tog.toggled.connect(func(v: bool) -> void: _mods_working[idx]["enabled"] = v)
		hb.add_child(tog)

		var mv: VBoxContainer = VBoxContainer.new()
		mv.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		mv.add_theme_constant_override("separation", UITheme.space(0.5))
		var name_row: HBoxContainer = HBoxContainer.new()
		name_row.add_theme_constant_override("separation", UITheme.space(2))
		name_row.add_child(UITheme.label(str(m.get("name", m.get("id", ""))), "text_primary", "font_size_base", true))
		name_row.add_child(UIChip.new("v%s" % str(m.get("version", "1.0")), "neutral"))
		mv.add_child(name_row)
		var dl: Label = _hint(str(m.get("description", "")))
		mv.add_child(dl)
		mv.add_child(UITheme.label("id: " + str(m.get("id", "")), "text_muted", "font_size_hud"))
		hb.add_child(mv)

		var up_b: UIButton = UIButton.new("", "icon", "chevron-up")
		up_b.disabled = (idx == 0)
		up_b.pressed.connect(func() -> void: _swap_mod(idx, idx - 1))
		hb.add_child(up_b)
		var dn_b: UIButton = UIButton.new("", "icon", "chevron-down")
		dn_b.disabled = (idx == _mods_working.size() - 1)
		dn_b.pressed.connect(func() -> void: _swap_mod(idx, idx + 1))
		hb.add_child(dn_b)
		_mods_box.add_child(card)


func _swap_mod(i: int, j: int) -> void:
	if j < 0 or j >= _mods_working.size():
		return
	var tmp: Dictionary = _mods_working[i]
	_mods_working[i] = _mods_working[j]
	_mods_working[j] = tmp
	_rebuild_mods_tab()


func _save_and_reload_mods() -> void:
	var pkg_id: String = str(_pkg.get("manifest", {}).get("package_id", ""))
	var dis: Dictionary = {}
	var ord: Array = []
	for m in _mods_working:
		var mid: String = str(m.get("id", ""))
		ord.append(mid)
		if not bool(m.get("enabled", true)):
			dis[mid] = true
	ModOverlayScript.save_mod_prefs(pkg_id, {"disabled": dis, "order": ord})
	reload_mods_requested.emit()


## ------------------------------------------------------------ 插件 / 特效

func _rebuild_addons_tab() -> void:
	for ch in _addons_box.get_children():
		ch.queue_free()
	if _plugin_host == null:
		return

	_addons_box.add_child(UITheme.label("功能扩展插件（plugins/addons/）", "accent", "font_size_base", true))
	if _plugin_host.addon_manifests.is_empty():
		_addons_box.add_child(_hint("没有检测到本地功能插件。"))
	for mf in _plugin_host.addon_manifests:
		var aid: String = str(mf.get("id", ""))
		var card: UIPanel = _card(not _plugin_host.disabled_addons.has(aid))
		var hb: HBoxContainer = HBoxContainer.new()
		hb.add_theme_constant_override("separation", UITheme.space(4))
		card.add_child(hb)
		var tog: UIToggle = UIToggle.new(not _plugin_host.disabled_addons.has(aid))
		tog.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		tog.toggled.connect(func(v: bool) -> void: _plugin_host.set_addon_enabled(aid, v))
		hb.add_child(tog)
		var mv: VBoxContainer = VBoxContainer.new()
		mv.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		mv.add_child(UITheme.label("%s  ·  %s" % [str(mf.get("name", aid)), aid], "text_primary", "font_size_base", true))
		mv.add_child(_hint(str(mf.get("description", ""))))
		hb.add_child(mv)
		_addons_box.add_child(card)

	_addons_box.add_child(UITheme.label("特效包", "accent", "font_size_base", true))
	if _plugin_host.fx_packs_list.is_empty():
		_addons_box.add_child(_hint("没有检测到特效包。"))
	for fx in _plugin_host.fx_packs_list:
		var fc: UIPanel = _card(false)
		var m_keys: String = ", ".join(PackedStringArray((fx.get("transition_masks", {}) as Dictionary).keys()))
		var p_keys: String = ", ".join(PackedStringArray((fx.get("particle_presets", {}) as Dictionary).keys()))
		var box: VBoxContainer = VBoxContainer.new()
		box.add_child(UITheme.label(str(fx.get("name", fx.get("id", ""))), "text_primary", "font_size_base", true))
		if fx.has("description"):
			box.add_child(_hint(str(fx.get("description", ""))))
		else:
			box.add_child(_hint("转场遮罩：%s    粒子预设：%s" % [m_keys if m_keys != "" else "无", p_keys if p_keys != "" else "无"]))
		fc.add_child(box)
		_addons_box.add_child(fc)
