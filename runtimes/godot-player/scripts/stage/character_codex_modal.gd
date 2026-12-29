class_name CharacterCodexModal
extends UIModal
## 防剧透「实时登场人物志」（三级防剧透解锁 + 立绘表情/时期变体鉴赏台 + 人设卷宗）。

const EXPR_CN: Dictionary = {
	"neutral": "平静", "happy": "欣喜", "affection": "喜欢", "proud": "意气", "sad": "悲伤",
	"bitter": "苦涩", "gloomy": "阴郁", "hurt": "受创", "angry": "震怒",
	"serious": "凝重", "thinking": "沉思", "doubt": "狐疑", "surprised": "惊愕",
	"afraid": "惶恐", "awkward": "尴尬", "shy": "羞赧",
}

var _progress_lbl: Label
var _tab_seg: UISegmented
var _active_tab: String = "characters"
var _roster_vbox: VBoxContainer
var _portrait_panel: UIPanel
var _portrait_rect: TextureRect
var _variant_row: HBoxContainer
var _expr_flow: HFlowContainer
var _name_lbl: Label
var _group_chip: UIChip
var _first_met_lbl: Label
var _dossier_vbox: VBoxContainer

var _pkg: Dictionary = {}
var _loader: Node = null
var _tracker: RefCounted = null
var _onstage_ids: Dictionary = {}
var _audio_ref: Node = null

var _entries: Array[Dictionary] = []
var _gallery_entries: Array[Dictionary] = []
var _selected_cid: String = ""
var _selected_gallery_id: String = ""
var _cur_variant: String = "default"
var _cur_expr: String = "neutral"


func _init() -> void:
	super._init("登场人物志与名场面画廊", "", "users", Vector2(1560, 860))
	_build_ui()


func bind_audio(a: Node) -> void:
	_audio_ref = a


func _build_ui() -> void:
	var top_bar: HBoxContainer = HBoxContainer.new()
	top_bar.add_theme_constant_override("separation", UITheme.space(4))
	_tab_seg = UISegmented.new([
		{"id": "characters", "label": "登场人物志", "icon": "users"},
		{"id": "gallery", "label": "名场面与信物画廊", "icon": "image"},
	], 0)
	_tab_seg.selected.connect(func(tid: String, _idx: int) -> void:
		_switch_codex_tab(tid)
	)
	top_bar.add_child(_tab_seg)
	_progress_lbl = UITheme.label("", "text_muted", "font_size_hud")
	_progress_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_progress_lbl.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	top_bar.add_child(_progress_lbl)
	body.add_child(top_bar)

	var body_h: HBoxContainer = HBoxContainer.new()
	body_h.size_flags_vertical = Control.SIZE_EXPAND_FILL
	body_h.add_theme_constant_override("separation", UITheme.space(4))
	body.add_child(body_h)

	var left_panel: UIPanel = UIPanel.new("inset")
	left_panel.custom_minimum_size = Vector2(UITheme.px(290), 0)
	body_h.add_child(left_panel)
	var left_scroll: ScrollContainer = ScrollContainer.new()
	left_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	left_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	left_panel.add_child(left_scroll)
	_roster_vbox = VBoxContainer.new()
	_roster_vbox.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_roster_vbox.add_theme_constant_override("separation", UITheme.space(1.5))
	left_scroll.add_child(_roster_vbox)

	_portrait_panel = UIPanel.new("inset")
	_portrait_panel.custom_minimum_size = Vector2(UITheme.px(340), 0)
	body_h.add_child(_portrait_panel)
	var st_v: VBoxContainer = VBoxContainer.new()
	st_v.add_theme_constant_override("separation", UITheme.space(2.5))
	_portrait_panel.add_child(st_v)

	_variant_row = HBoxContainer.new()
	_variant_row.alignment = BoxContainer.ALIGNMENT_CENTER
	_variant_row.add_theme_constant_override("separation", UITheme.space(1.5))
	st_v.add_child(_variant_row)

	_portrait_rect = TextureRect.new()
	_portrait_rect.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_portrait_rect.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	_portrait_rect.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	st_v.add_child(_portrait_rect)

	_expr_flow = HFlowContainer.new()
	_expr_flow.alignment = FlowContainer.ALIGNMENT_CENTER
	_expr_flow.add_theme_constant_override("h_separation", UITheme.space(1.5))
	_expr_flow.add_theme_constant_override("v_separation", UITheme.space(1.5))
	st_v.add_child(_expr_flow)

	var right_card: UIPanel = UIPanel.new("card")
	right_card.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	body_h.add_child(right_card)
	var r_scroll: ScrollContainer = ScrollContainer.new()
	r_scroll.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	r_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	r_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	right_card.add_child(r_scroll)

	var rv: VBoxContainer = VBoxContainer.new()
	rv.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	rv.add_theme_constant_override("separation", UITheme.space(3))
	r_scroll.add_child(rv)

	var title_row: HBoxContainer = HBoxContainer.new()
	title_row.add_theme_constant_override("separation", UITheme.space(3))
	_name_lbl = UITheme.label("", "text_primary", "font_size_title", true, "title")
	_name_lbl.add_theme_font_size_override("font_size", UITheme.fsize("font_size_title") - 12)
	title_row.add_child(_name_lbl)
	_group_chip = UIChip.new("", "accent")
	_group_chip.visible = false
	_group_chip.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	title_row.add_child(_group_chip)
	rv.add_child(title_row)

	_first_met_lbl = UITheme.label("", "text_muted", "font_size_hud")
	rv.add_child(_first_met_lbl)

	var rule: ColorRect = ColorRect.new()
	rule.custom_minimum_size = Vector2(0, 1)
	rule.color = UITheme.col("border", 0.8)
	rv.add_child(rule)

	_dossier_vbox = VBoxContainer.new()
	_dossier_vbox.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_dossier_vbox.add_theme_constant_override("separation", UITheme.space(3))
	rv.add_child(_dossier_vbox)


func _current_profile(spec: Dictionary, past_source: Callable) -> Dictionary:
	var ext: Variant = spec.get("extensions")
	if not ext is Dictionary or not ext.get("n2s.profiles") is Array:
		return spec
	var end_id: String = str(ext.get("n2s.profile_complete_at", ""))
	if end_id != "" and past_source.call(end_id):
		return spec
	var current := spec.duplicate()
	var profile: Dictionary = {}
	for row in ext["n2s.profiles"]:
		if row is Dictionary and row.get("through") is String and (row["through"] == "" or past_source.call(row["through"])):
			profile = row
	for key in ["group", "aliases", "description", "persona", "habits", "catchphrases", "style_tags"]:
		current[key] = profile.get(key)
	current["default_expression"] = profile.get("default_expression", "neutral")
	return current


func open_codex(
	pkg: Dictionary, loader: Node, tracker: RefCounted, onstage_state: Dictionary, name_visible: Callable, past_source: Callable
) -> void:
	_pkg = pkg
	_loader = loader
	_tracker = tracker
	_onstage_ids = onstage_state

	_entries.clear()
	var raw_chars: Array = pkg.get("characters", [])
	if raw_chars.is_empty():
		var by_id: Dictionary = pkg.get("characters_by_id", {})
		for k in by_id.keys():
			raw_chars.append(by_id[k])

	var named_list: Array[Dictionary] = []
	var anonymous_list: Array[Dictionary] = []
	var locked_list: Array[Dictionary] = []

	for c in raw_chars:
		if typeof(c) != TYPE_DICTIONARY:
			continue
		var cid: String = str(c.get("id", ""))
		if cid == "" or cid in ["char_unknown", "char_crowd"]:
			continue
		var met_info: Dictionary = tracker.met_characters.get(cid, {})
		var is_met: bool = tracker.met_characters.has(cid)
		var is_named: bool = is_met and bool(met_info.get("named", false)) and name_visible.call(cid)
		var spec: Dictionary = _current_profile(c, past_source) if is_named else c
		var item: Dictionary = {"cid": cid, "spec": spec, "met": is_met, "named": is_named, "info": met_info}
		if is_named:
			named_list.append(item)
		elif is_met:
			anonymous_list.append(item)
		else:
			locked_list.append(item)

	_entries.append_array(named_list)
	_entries.append_array(anonymous_list)
	_entries.append_array(locked_list)
	_collect_gallery_entries(pkg, tracker)
	_switch_codex_tab(_active_tab)
	open()


func _collect_gallery_entries(pkg: Dictionary, tracker: RefCounted) -> void:
	_gallery_entries.clear()
	var assets_arr: Array = pkg.get("assets", [])
	if assets_arr.is_empty():
		var assets_map: Dictionary = pkg.get("assets_by_id", {})
		for k in assets_map.keys():
			assets_arr.append(assets_map[k])
	var unlocked_list: Array[Dictionary] = []
	var locked_list: Array[Dictionary] = []
	for raw_a in assets_arr:
		if typeof(raw_a) != TYPE_DICTIONARY:
			continue
		var kind_s: String = str(raw_a.get("kind", ""))
		if kind_s not in ["cg", "item"]:
			continue
		var aid: String = str(raw_a.get("id", ""))
		if aid == "":
			continue
		var req: Dictionary = raw_a.get("request", {}) if typeof(raw_a.get("request")) == TYPE_DICTIONARY else {}
		var info: Dictionary = tracker.unlocked_cgs.get(aid, {}) if kind_s == "cg" else tracker.unlocked_items.get(aid, {})
		var is_unlocked: bool = not info.is_empty()
		var display_title: String = str(info.get("title" if kind_s == "cg" else "label", ""))
		if display_title == "":
			display_title = str(req.get("prompt_hint", aid)).substr(0, 24)
		var entry: Dictionary = {
			"id": aid,
			"kind": kind_s,
			"unlocked": is_unlocked,
			"title": display_title,
			"info": info,
			"request": req,
		}
		if is_unlocked:
			unlocked_list.append(entry)
		else:
			locked_list.append(entry)
	_gallery_entries.append_array(unlocked_list)
	_gallery_entries.append_array(locked_list)


func _switch_codex_tab(tid: String) -> void:
	_active_tab = "gallery" if tid == "gallery" else "characters"
	if _tab_seg != null:
		_tab_seg.select(1 if _active_tab == "gallery" else 0, false)
	if _active_tab == "gallery":
		_portrait_panel.custom_minimum_size.x = UITheme.px(520)
		var unlocked_g: int = 0
		for ge in _gallery_entries:
			if bool(ge.get("unlocked", false)):
				unlocked_g += 1
		_progress_lbl.text = "已收录名场面与信物：%d / %d 项" % [unlocked_g, _gallery_entries.size()]
		_rebuild_gallery_buttons()
		if _gallery_entries.is_empty():
			for ch in _variant_row.get_children():
				ch.queue_free()
			for ch in _expr_flow.get_children():
				ch.queue_free()
			for ch in _dossier_vbox.get_children():
				ch.queue_free()
			_portrait_panel.hide()
			_name_lbl.text = "暂无名场面或信物条目"
			_group_chip.visible = false
			_first_met_lbl.text = "本作品尚未包含高潮事件 CG 或关键信物特写。"
		else:
			var pick_gid: String = _selected_gallery_id
			var found_g: bool = false
			for ge in _gallery_entries:
				if str(ge["id"]) == pick_gid:
					found_g = true
					break
			if not found_g:
				pick_gid = str(_gallery_entries[0]["id"])
			_select_gallery_entry(pick_gid)
		return

	_portrait_panel.custom_minimum_size.x = UITheme.px(340)
	var total_cnt: int = _entries.size()
	var named_cnt: int = 0
	var unlocked_cnt: int = 0
	for e in _entries:
		if bool(e.get("met", false)):
			unlocked_cnt += 1
		if bool(e.get("named", false)):
			named_cnt += 1
	_progress_lbl.text = "已结识人物：%d / %d 位（真名揭晓 %d 位）" % [unlocked_cnt, total_cnt, named_cnt]
	_rebuild_roster_buttons()
	if not _entries.is_empty():
		var pick_id: String = _selected_cid
		var found: bool = false
		for e in _entries:
			if str(e["cid"]) == pick_id and bool(e["met"]):
				found = true
				break
		if not found:
			pick_id = str(_entries[0]["cid"])
		_select_character(pick_id)


func _rebuild_gallery_buttons() -> void:
	for ch in _roster_vbox.get_children():
		ch.queue_free()
	for ge in _gallery_entries:
		var gid: String = str(ge["id"])
		var is_un: bool = bool(ge["unlocked"])
		var is_sel: bool = (gid == _selected_gallery_id)
		var kind_tag: String = "【事件 CG】 " if str(ge["kind"]) == "cg" else "【关键信物】 "
		var btn: Button = Button.new()
		btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		btn.custom_minimum_size = Vector2(0, UITheme.px(48))
		btn.alignment = HORIZONTAL_ALIGNMENT_LEFT
		btn.text = (kind_tag + str(ge["title"])) if is_un else (kind_tag + "尚未解锁")
		btn.icon = UITheme.icon("lock", UITheme.col("text_muted"), UITheme.px(16)) if not is_un else null
		var accent: Color = UITheme.col("accent")
		var base: Dictionary = {
			"bw_left": 5 if is_sel else (3 if is_un else 2),
			"border": accent if (is_sel or is_un) else UITheme.col("border", 0.6),
			"bg": UITheme.col("accent", 0.14) if is_sel else UITheme.col("bg_panel", 0.8 if is_un else 0.4),
			"border_width": 1.0, "pad_h": float(UITheme.space(3.5)), "pad_v": float(UITheme.space(2)),
		}
		var hov: Dictionary = base.duplicate()
		hov["bg"] = UITheme.col("text_primary", 0.08)
		btn.add_theme_stylebox_override("normal", UITheme.style_with("panel.inset", base))
		btn.add_theme_stylebox_override("hover", UITheme.style_with("panel.inset", hov))
		btn.add_theme_stylebox_override("pressed", UITheme.style_with("panel.inset", hov))
		btn.add_theme_stylebox_override("focus", UITheme.style("focus"))
		btn.add_theme_font_override("font", UITheme.font("body", is_sel))
		btn.add_theme_font_size_override("font_size", UITheme.fsize())
		btn.add_theme_color_override("font_color", UITheme.col("text_primary") if is_un else UITheme.col("text_muted"))
		btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		btn.pressed.connect(func() -> void:
			_select_gallery_entry(gid)
		)
		_roster_vbox.add_child(btn)


func _select_gallery_entry(gid: String) -> void:
	_selected_gallery_id = gid
	_rebuild_gallery_buttons()
	var target: Dictionary = {}
	for ge in _gallery_entries:
		if str(ge["id"]) == gid:
			target = ge
			break
	if target.is_empty():
		return
	for ch in _variant_row.get_children():
		ch.queue_free()
	for ch in _expr_flow.get_children():
		ch.queue_free()
	for ch in _dossier_vbox.get_children():
		ch.queue_free()
	_portrait_rect.texture = null
	var is_un: bool = bool(target["unlocked"])
	var kind_s: String = str(target["kind"])
	if not is_un:
		_portrait_panel.hide()
		_name_lbl.text = "尚未解锁的" + ("高潮事件 CG" if kind_s == "cg" else "关键信物")
		_group_chip.visible = false
		_first_met_lbl.text = "推进章节剧情至关键时刻后自动点亮收录。"
		return
	_portrait_panel.show()
	var tex: Texture2D = _loader.load_texture_by_asset_id(_pkg, gid) if _loader != null else null
	_portrait_rect.texture = tex
	if tex != null:
		var is_px: bool = (tex.get_width() <= 192 or tex.get_height() <= 192)
		_portrait_rect.texture_filter = CanvasItem.TEXTURE_FILTER_NEAREST if is_px else CanvasItem.TEXTURE_FILTER_LINEAR
	_name_lbl.text = str(target["title"])
	_group_chip.visible = true
	_group_chip.text = "高潮事件 CG" if kind_s == "cg" else "关键叙事信物"
	var info: Dictionary = target["info"]
	var sc_id: String = str(info.get("scene_id", ""))
	var sc_dict: Dictionary = _pkg.get("scenes", {}).get(sc_id, {})
	var sc_t: String = str(sc_dict.get("title", sc_id)) if not sc_dict.is_empty() else sc_id
	_first_met_lbl.text = ("解锁幕次：" + sc_t) if sc_t != "" else "已在剧情中解锁"
	var req: Dictionary = target["request"]
	var hint: String = str(req.get("prompt_hint", ""))
	if hint != "":
		_add_dossier_section("画面纪要", hint)


func _rebuild_roster_buttons() -> void:
	for ch in _roster_vbox.get_children():
		ch.queue_free()

	for item in _entries:
		var cid: String = str(item["cid"])
		var spec: Dictionary = item["spec"]
		var is_met: bool = bool(item["met"])
		var is_named: bool = bool(item["named"])
		var is_sel: bool = (cid == _selected_cid)
		var onstage: bool = _onstage_ids.has(cid)

		var accent: Color = UITheme.col("accent")
		var nc_raw: String = str(spec.get("name_color", "")) if spec.get("name_color") != null else ""
		if is_named and nc_raw != "":
			accent = VNStyle.adapt_character_color(nc_raw)

		var label_txt: String = "尚未登场人物"
		if is_named:
			label_txt = ("● " if onstage else "   ") + str(spec.get("display_name", cid))
			var grp: String = str(spec.get("group", "")) if spec.get("group") != null else ""
			if grp != "":
				label_txt += "  ·  " + grp
		elif is_met:
			label_txt = ("● " if onstage else "   ") + "？？？ · 神秘人物"

		var btn: Button = Button.new()
		btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		btn.custom_minimum_size = Vector2(0, UITheme.px(48))
		btn.alignment = HORIZONTAL_ALIGNMENT_LEFT
		btn.text = label_txt
		btn.icon = UITheme.icon("lock", UITheme.col("text_muted"), UITheme.px(16)) if not is_met else null
		var bar: int = 5 if is_sel else (3 if is_met else 2)
		var base: Dictionary = {"bw_left": bar, "border": accent if is_sel else (accent if is_named else UITheme.col("border", 0.6)),
			"bg": UITheme.col("accent", 0.14) if is_sel else UITheme.col("bg_panel", 0.8 if is_met else 0.4),
			"border_width": 1.0, "pad_h": float(UITheme.space(3.5)), "pad_v": float(UITheme.space(2))}
		var hov: Dictionary = base.duplicate()
		hov["bg"] = UITheme.col("text_primary", 0.08)
		btn.add_theme_stylebox_override("normal", UITheme.style_with("panel.inset", base))
		btn.add_theme_stylebox_override("hover", UITheme.style_with("panel.inset", hov))
		btn.add_theme_stylebox_override("pressed", UITheme.style_with("panel.inset", hov))
		btn.add_theme_stylebox_override("focus", UITheme.style("focus"))
		btn.add_theme_font_override("font", UITheme.font("body", is_sel))
		btn.add_theme_font_size_override("font_size", UITheme.fsize())
		var txt_col: Color = UITheme.col("text_primary") if is_met else UITheme.col("text_muted")
		btn.add_theme_color_override("font_color", txt_col)
		btn.add_theme_color_override("font_hover_color", UITheme.col("text_primary"))
		btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		btn.pressed.connect(func() -> void:
			_select_character(cid)
		)
		_roster_vbox.add_child(btn)


func _select_character(cid: String) -> void:
	_selected_cid = cid
	_rebuild_roster_buttons()

	var target: Dictionary = {}
	for e in _entries:
		if str(e["cid"]) == cid:
			target = e
			break
	if target.is_empty():
		return

	var spec: Dictionary = target["spec"]
	var is_met: bool = bool(target["met"])
	var is_named: bool = bool(target["named"])
	var info: Dictionary = target["info"]

	for ch in _variant_row.get_children():
		ch.queue_free()
	for ch in _expr_flow.get_children():
		ch.queue_free()
	for ch in _dossier_vbox.get_children():
		ch.queue_free()
	_portrait_rect.texture = null
	_portrait_panel.hide()

	if not is_met:
		_name_lbl.text = "未知人物"
		_group_chip.visible = false
		_first_met_lbl.text = "尚未在已读剧情中登场"
		_add_dossier_section("状态说明", "该角色尚未在您经历的章节中露面。为保障阅读悬念与初见惊喜，人物立绘与卷宗将在其正式出场后自动收录。")
		return

	var first_sc: String = str(info.get("first_scene", ""))
	var sc_dict: Dictionary = _pkg.get("scenes", {}).get(first_sc, {})
	var sc_t: String = str(sc_dict.get("title", first_sc)) if not sc_dict.is_empty() else first_sc
	_first_met_lbl.text = ("初识章节：" + sc_t) if sc_t != "" else "已在故事中登场"

	if not is_named:
		_name_lbl.text = "？？？"
		_group_chip.visible = true
		_group_chip.text = "身份未明"
		_add_dossier_section("解锁条件", "剧情揭晓身份后解锁人物立绘与卷宗。")
		return

	var seen_vars: Array = info.get("variants", ["default"]) if typeof(info.get("variants")) == TYPE_ARRAY else ["default"]
	if seen_vars.is_empty():
		seen_vars = ["default"]
	_cur_variant = str(seen_vars[0])
	_cur_expr = str(spec.get("default_expression", "neutral"))
	_portrait_panel.show()
	_refresh_portrait_preview(cid)

	_name_lbl.text = str(spec.get("display_name", cid))
	var grp_s: String = str(spec.get("group", "")) if spec.get("group") != null else ""
	_group_chip.visible = (grp_s != "")
	_group_chip.text = grp_s

	_rebuild_variant_and_expr_pills(cid, seen_vars, spec)

	var aliases: Array = spec.get("aliases", []) if typeof(spec.get("aliases")) == TYPE_ARRAY else []
	if not aliases.is_empty():
		var a_strs: PackedStringArray = PackedStringArray()
		for a in aliases:
			if str(a) != "" and str(a) != _name_lbl.text:
				a_strs.append(str(a))
		if not a_strs.is_empty():
			_add_dossier_section("称谓与别号", "  /  ".join(a_strs))

	var desc: String = str(spec.get("description", "")) if spec.get("description") != null else ""
	if desc != "":
		_add_dossier_section("人物小传", desc)

	var persona: String = str(spec.get("persona", "")) if spec.get("persona") != null else ""
	if persona != "" and persona != desc:
		_add_dossier_section("性情与风骨", persona)

	var style_tags: Array = spec.get("style_tags", []) if typeof(spec.get("style_tags")) == TYPE_ARRAY else []
	if not style_tags.is_empty():
		var st_arr: PackedStringArray = PackedStringArray()
		for st_item in style_tags:
			if str(st_item) != "":
				st_arr.append("· " + str(st_item))
		if not st_arr.is_empty():
			_add_dossier_section("形貌特征", "    ".join(st_arr))

	var habits: Array = spec.get("habits", []) if typeof(spec.get("habits")) == TYPE_ARRAY else []
	var catchp: Array = spec.get("catchphrases", []) if typeof(spec.get("catchphrases")) == TYPE_ARRAY else []
	var notes: PackedStringArray = PackedStringArray()
	for h in habits:
		if str(h) != "":
			notes.append("· 举止习惯：" + str(h))
	for cp in catchp:
		if str(cp) != "":
			notes.append("· 惯用言辞：「" + str(cp) + "」")
	if not notes.is_empty():
		_add_dossier_section("言行细节", "\n".join(notes))


func _rebuild_variant_and_expr_pills(cid: String, seen_vars: Array, spec: Dictionary) -> void:
	for ch in _variant_row.get_children():
		ch.queue_free()
	if seen_vars.size() > 1:
		var var_opts: Array = []
		var var_idx: int = 0
		for i in range(seen_vars.size()):
			var vs: String = str(seen_vars[i])
			var_opts.append({"id": vs, "label": "常态" if vs == "default" else ("变体 · " + vs)})
			if vs == _cur_variant:
				var_idx = i
		var var_seg: UISegmented = UISegmented.new(var_opts, var_idx)
		var_seg.selected.connect(func(vid: String, _i: int) -> void:
			_cur_variant = vid
			_refresh_portrait_preview(cid)
		)
		_variant_row.add_child(var_seg)

	for ch in _expr_flow.get_children():
		ch.queue_free()
	var exprs: Array = spec.get("expressions", ["neutral"]) if typeof(spec.get("expressions")) == TYPE_ARRAY else ["neutral"]
	var shown: int = 0
	for ex in exprs:
		if shown >= 7:
			break
		var es: String = str(ex)
		var eb: UIButton = UIButton.new(str(EXPR_CN.get(es, es)), "primary" if es == _cur_expr else "ghost")
		eb.font_key = "font_size_hud"
		eb.pressed.connect(func() -> void:
			_cur_expr = es
			_refresh_portrait_preview(cid)
			_rebuild_variant_and_expr_pills(cid, seen_vars, spec)
		)
		_expr_flow.add_child(eb)
		shown += 1


func _refresh_portrait_preview(cid: String) -> void:
	if _loader == null:
		return
	var tex: Texture2D = _loader.resolve_portrait_texture(_pkg, cid, _cur_expr, _cur_variant, true)
	_portrait_rect.texture = tex
	if tex != null:
		var is_px: bool = (tex.get_width() <= 160 or tex.get_height() <= 160)
		_portrait_rect.texture_filter = CanvasItem.TEXTURE_FILTER_NEAREST if is_px else CanvasItem.TEXTURE_FILTER_LINEAR
	_portrait_rect.self_modulate = Color.WHITE


func _add_dossier_section(heading: String, content: String) -> void:
	var sec: VBoxContainer = VBoxContainer.new()
	sec.add_theme_constant_override("separation", UITheme.space(1))
	sec.add_child(UITheme.label(heading, "accent", "font_size_hud", true))
	var cl: Label = UITheme.label(content, "text_primary", "font_size_base")
	cl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	sec.add_child(cl)
	_dossier_vbox.add_child(sec)
