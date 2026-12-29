class_name StudioCharacterPanel
extends VBoxContainer
## 角色与地点页：左侧角色卡片列表（姓氏印章 + 提及次数条），右侧卷宗编辑、
## 误拆归并与原文证据抽样；另有地点卡片页。所有修正无损写入 overrides.json。
##
## 兼容：保留 char_list.select(i) / char_list.item_count / _on_item_selected(i) 供脚本与冒烟测试使用。

signal override_submitted(payload: Dictionary)
signal override_deleted(override_id: String)
signal portrait_preview_requested(character_id: String, expression: String)
signal portrait_image_requested(title: String, texture: Texture2D, background: String)
signal review_requested()
signal preview_scope_requested(scope_id: String)
signal outfits_requested(character: String, variant: String, anchor: String)

const LoadingView = preload("res://scripts/ui/ui_workshop_loading.gd")

enum SortMode { COUNT_DESC, COUNT_ASC, NAME_ASC, NAME_DESC }

const PREVIEW_EXPRS: Array = [
	{"id": "neutral", "label": "平静"},
	{"id": "happy", "label": "开心"},
	{"id": "angry", "label": "愤怒"},
	{"id": "sad", "label": "悲伤"},
	{"id": "surprised", "label": "惊讶"},
	{"id": "serious", "label": "严肃"},
]

var info_label: Label
var sub_tabs: TabContainer
var char_list: Object

var new_char_edit: LineEdit
var name_edit: LineEdit
var group_edit: LineEdit
var aliases_edit: LineEdit
var desc_edit: LineEdit
var merge_target_opt: OptionButton
var evidence_rtl: RichTextLabel
var overrides_hbox: HFlowContainer
var locations_vbox: VBoxContainer

var _characters: Array = []
var _locations: Array = []
var _evidence_map: Dictionary = {}
var _counts_map: Dictionary = {}
var _overrides: Array = []
var _selected_id: String = ""
var _merge_ids: Array[String] = []
var _sort_picker: OptionButton
var _location_sort_picker: OptionButton
var _cards_box: VBoxContainer
var _card_buttons: Array[Button] = []
var _seg: UISegmented
var _detail_title: Label
var outfits := UIButton.new("管理造型", "secondary", "image")
var _inputs: Array[Control] = []
var _max_count: int = 1
var _merge_btn: UIButton
var _merge_progress: UIProgress
var review_btn: UIButton
var _portrait_rect: TextureRect
var _portrait_view: UIButton
var _portrait_expr_lbl: Label
var _preview_expr: String = "neutral"
var _preview_cache: Dictionary = {}
var _busy: bool = false
var _merge_pending: bool = false
var _scope_picker: OptionButton
var _viewing_preview: bool = false
var _project_only_controls: Array[Control] = []
var _project_id: String = ""
var _load_view: LoadingView
var _views: HBoxContainer


class _ListFacade extends RefCounted:
	var _owner: Object
	var item_count: int:
		get:
			return (_owner.get("_characters") as Array).size()

	func _init(owner: Object) -> void:
		_owner = owner

	func select(index: int) -> void:
		_owner.call("_mark_selected", index)

	func clear() -> void:
		pass


func _init() -> void:
	size_flags_horizontal = Control.SIZE_EXPAND_FILL
	size_flags_vertical = Control.SIZE_EXPAND_FILL
	add_theme_constant_override("separation", UITheme.space(3))
	add_to_group(UITheme.GROUP)
	char_list = _ListFacade.new(self)
	_build_ui()


func _build_ui() -> void:
	var top_bar := HFlowContainer.new()
	top_bar.add_theme_constant_override("h_separation", UITheme.space(3))
	info_label = UITheme.label("尚未识别人物与地点", "text_muted", "font_size_base")
	info_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	top_bar.add_child(info_label)

	review_btn = UIButton.new("查看待确认合并", "ghost")
	review_btn.hide()
	review_btn.pressed.connect(func() -> void: review_requested.emit())
	top_bar.add_child(review_btn)
	add_child(top_bar)

	_seg = UISegmented.new([
		{"id": "cast", "label": "登场人物", "icon": "users"},
		{"id": "places", "label": "舞台地点", "icon": "map-pin"},
	], 0)
	_seg.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
	_seg.selected.connect(func(_id: String, idx: int) -> void: sub_tabs.current_tab = idx)
	_views = HBoxContainer.new()
	_views.add_theme_constant_override("separation", UITheme.space(3))
	add_child(_views)
	_views.add_child(_seg)
	_scope_picker = OptionButton.new()
	_scope_picker.fit_to_longest_item = false
	_scope_picker.custom_minimum_size.x = UITheme.px(184)
	_scope_picker.hide()
	_scope_picker.item_selected.connect(func(index: int) -> void:
		preview_scope_requested.emit(str(_scope_picker.get_item_metadata(index)))
	)
	_views.add_child(_scope_picker)

	_load_view = LoadingView.new("users")
	add_child(_load_view)

	sub_tabs = TabContainer.new()
	sub_tabs.tabs_visible = false
	sub_tabs.size_flags_vertical = Control.SIZE_EXPAND_FILL
	add_child(sub_tabs)

	# ---------------- 人物页 ----------------
	var cast_split: HBoxContainer = HBoxContainer.new()
	cast_split.name = "cast"
	cast_split.add_theme_constant_override("separation", UITheme.space(3))
	sub_tabs.add_child(cast_split)

	var left_card: UIPanel = UIPanel.new("card", {"pad_h": float(UITheme.space(3)), "pad_v": float(UITheme.space(3))})
	left_card.custom_minimum_size = Vector2(UITheme.px(330), 0)
	cast_split.add_child(left_card)
	var left_v: VBoxContainer = VBoxContainer.new()
	left_v.add_theme_constant_override("separation", UITheme.space(2))
	left_card.add_child(left_v)
	var scroll: ScrollContainer = ScrollContainer.new()
	scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_RESERVE
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	_sort_picker = _make_sort_picker(scroll, _build_cards)
	_sort_picker.tooltip_text = "出场次数按原文中提及角色名或别名的片段数统计"
	left_v.add_child(_sort_picker)
	left_v.add_child(scroll)
	_cards_box = VBoxContainer.new()
	_cards_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_cards_box.add_theme_constant_override("separation", UITheme.space(1))
	scroll.add_child(_cards_box)

	var add_row: HBoxContainer = HBoxContainer.new()
	add_row.add_theme_constant_override("separation", UITheme.space(2))
	new_char_edit = UIField.line("补充遗漏的角色名…")
	add_row.add_child(new_char_edit)
	var add_btn: UIButton = UIButton.new("", "secondary", "user-plus")
	add_btn.tooltip_text = "新增角色"
	add_btn.pressed.connect(_on_add_character)
	add_row.add_child(add_btn)
	left_v.add_child(add_row)
	_project_only_controls.append(add_row)

	var detail_card: UIPanel = UIPanel.new("card", {"pad_h": float(UITheme.space(5)), "pad_v": float(UITheme.space(4))})
	detail_card.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	cast_split.add_child(detail_card)
	var dscroll: ScrollContainer = ScrollContainer.new()
	dscroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_RESERVE
	dscroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	detail_card.add_child(dscroll)
	var dv: VBoxContainer = VBoxContainer.new()
	dv.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	dv.add_theme_constant_override("separation", UITheme.space(3))
	dscroll.add_child(dv)

	var hero_row: HBoxContainer = HBoxContainer.new()
	hero_row.add_theme_constant_override("separation", UITheme.space(4))
	dv.add_child(hero_row)

	var portrait_card: UIPanel = UIPanel.new("inset", {"pad_h": float(UITheme.space(2)), "pad_v": float(UITheme.space(2))})
	portrait_card.custom_minimum_size = Vector2(UITheme.px(116), UITheme.px(186))
	var pv_col: VBoxContainer = VBoxContainer.new()
	pv_col.alignment = BoxContainer.ALIGNMENT_CENTER
	pv_col.add_theme_constant_override("separation", 4)
	portrait_card.add_child(pv_col)
	portrait_card.clip_contents = true
	_portrait_rect = TextureRect.new()
	_portrait_rect.custom_minimum_size = Vector2(UITheme.px(96), UITheme.px(150))
	_portrait_rect.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	_portrait_rect.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	_portrait_rect.tooltip_text = "双击查看立绘"
	_portrait_rect.gui_input.connect(func(ev: InputEvent) -> void:
		if ev is InputEventMouseButton and ev.pressed and ev.button_index == MOUSE_BUTTON_LEFT and ev.double_click:
			_show_portrait_image()
	)
	pv_col.add_child(_portrait_rect)
	_portrait_expr_lbl = UITheme.label("", "text_muted", "font_size_hud")
	_portrait_expr_lbl.clip_text = true
	_portrait_expr_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	pv_col.add_child(_portrait_expr_lbl)
	_portrait_view = UIButton.new("查看立绘", "secondary", "image")
	_portrait_view.disabled = true
	_portrait_view.pressed.connect(_show_portrait_image)
	pv_col.add_child(_portrait_view)
	hero_row.add_child(portrait_card)
	_project_only_controls.append(portrait_card)

	var hero_meta: VBoxContainer = VBoxContainer.new()
	hero_meta.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	hero_meta.add_theme_constant_override("separation", UITheme.space(2))
	hero_row.add_child(hero_meta)

	_detail_title = UITheme.label("角色卷宗", "text_primary", "font_size_base", true, "title")
	_detail_title.add_theme_font_size_override("font_size", UITheme.fsize("font_size_title") - 18)
	hero_meta.add_child(_detail_title)
	_detail_title.clip_text = true
	var edit_hint: Label = UITheme.label("修正会写入 overrides.json，可随时撤销。", "text_muted", "font_size_hud")
	hero_meta.add_child(edit_hint)
	_project_only_controls.append(edit_hint)

	var expr_bar: HFlowContainer = HFlowContainer.new()
	outfits.font_key = "font_size_hud"
	outfits.pressed.connect(func() -> void:
		if _selected_id != "":
			outfits_requested.emit(_selected_id, "default", "")
	)
	expr_bar.add_child(outfits)
	_project_only_controls.append(outfits)
	expr_bar.add_theme_constant_override("h_separation", UITheme.space(1.5))
	expr_bar.add_theme_constant_override("v_separation", UITheme.space(1))
	for ep in PREVIEW_EXPRS:
		var eid: String = str(ep["id"])
		var elbl: String = str(ep["label"])
		var eb: UIButton = UIButton.new(elbl, "ghost")
		eb.font_key = "font_size_hud"
		eb.pressed.connect(func() -> void:
			_preview_expr = eid
			if _selected_id != "":
				_request_or_apply_portrait(_selected_id, _preview_expr)
		)
		expr_bar.add_child(eb)
	hero_meta.add_child(expr_bar)
	_project_only_controls.append(expr_bar)

	name_edit = UIField.line("标准姓名")
	group_edit = UIField.line("如：断剑门 / 朝廷 / 鲁镇")
	var ng_row: HBoxContainer = HBoxContainer.new()
	ng_row.add_theme_constant_override("separation", UITheme.space(3))
	ng_row.add_child(UIField.new("标准姓名", name_edit))
	ng_row.add_child(UIField.new("所属阵营", group_edit))
	var save_id_btn: UIButton = UIButton.new("保存", "secondary", "save")
	save_id_btn.size_flags_vertical = Control.SIZE_SHRINK_END
	save_id_btn.pressed.connect(_on_save_identity)
	ng_row.add_child(save_id_btn)
	_project_only_controls.append(save_id_btn)
	dv.add_child(ng_row)

	aliases_edit = UIField.line("多个称谓用逗号分隔，如：师姐, 苏姑娘")
	dv.add_child(_edit_row("称谓别名", aliases_edit, "保存", _on_save_aliases))
	desc_edit = UIField.line("角色身份、性格与外貌简述（会展示在游戏人物志中）")
	dv.add_child(_edit_row("人设简介", desc_edit, "保存", _on_save_desc))

	merge_target_opt = OptionButton.new()
	merge_target_opt.fit_to_longest_item = false
	merge_target_opt.clip_text = true
	merge_target_opt.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	var mg_row: HBoxContainer = HBoxContainer.new()
	mg_row.add_theme_constant_override("separation", UITheme.space(3))
	mg_row.add_child(UIField.new("合并误拆（把当前角色并入目标）", merge_target_opt))
	_merge_btn = UIButton.new("并入", "danger", "merge")
	_merge_btn.size_flags_vertical = Control.SIZE_SHRINK_END
	_merge_btn.pressed.connect(_on_merge_into_target)
	mg_row.add_child(_merge_btn)
	var merge_section: VBoxContainer = VBoxContainer.new()
	merge_section.add_child(mg_row)
	_merge_progress = UIProgress.new()
	_merge_progress.hide()
	merge_section.add_child(_merge_progress)
	dv.add_child(merge_section)
	_project_only_controls.append(merge_section)

	dv.add_child(UITheme.label("原文出场原句抽样（辅助核对同名 / 敬称是否为同一人物）", "accent", "font_size_hud", true))
	var ev_box: UIPanel = UIPanel.new("inset", {"pad_h": float(UITheme.space(4)), "pad_v": float(UITheme.space(3))})
	ev_box.custom_minimum_size = Vector2(0, UITheme.px(150))
	ev_box.size_flags_vertical = Control.SIZE_EXPAND_FILL
	evidence_rtl = RichTextLabel.new()
	evidence_rtl.bbcode_enabled = true
	evidence_rtl.size_flags_vertical = Control.SIZE_EXPAND_FILL
	evidence_rtl.add_theme_stylebox_override("normal", StyleBoxEmpty.new())
	ev_box.add_child(evidence_rtl)
	dv.add_child(ev_box)

	overrides_hbox = HFlowContainer.new()
	overrides_hbox.add_theme_constant_override("h_separation", UITheme.space(2))
	overrides_hbox.add_theme_constant_override("v_separation", UITheme.space(1))
	dv.add_child(overrides_hbox)

	# ---------------- 地点页 ----------------
	var places := VBoxContainer.new()
	places.name = "places"
	places.add_theme_constant_override("separation", UITheme.space(2))
	sub_tabs.add_child(places)
	var loc_scroll: ScrollContainer = ScrollContainer.new()
	loc_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	loc_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	_location_sort_picker = _make_sort_picker(loc_scroll, _rebuild_locations_cards)
	_location_sort_picker.tooltip_text = "出场次数按地点卡片上的提及次数统计"
	_location_sort_picker.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
	places.add_child(_location_sort_picker)
	places.add_child(loc_scroll)
	locations_vbox = VBoxContainer.new()
	locations_vbox.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	locations_vbox.add_theme_constant_override("separation", UITheme.space(3))
	loc_scroll.add_child(locations_vbox)

	_inputs = [new_char_edit, name_edit, group_edit, aliases_edit, desc_edit, merge_target_opt,
		_scope_picker, _sort_picker, _location_sort_picker]
	refresh_theme()


func _make_sort_picker(scroll: ScrollContainer, rebuild: Callable) -> OptionButton:
	var picker := OptionButton.new()
	picker.add_item("出场次数 · 降序", SortMode.COUNT_DESC)
	picker.add_item("出场次数 · 升序", SortMode.COUNT_ASC)
	picker.add_item("名称 · 升序", SortMode.NAME_ASC)
	picker.add_item("名称 · 降序", SortMode.NAME_DESC)
	picker.item_selected.connect(func(_index: int) -> void:
		rebuild.call()
		scroll.scroll_vertical = 0
	)
	return picker


func _edit_row(label_txt: String, edit: LineEdit, btn_text: String, cb: Callable) -> Control:
	var row: HBoxContainer = HBoxContainer.new()
	row.add_theme_constant_override("separation", UITheme.space(3))
	row.add_child(UIField.new(label_txt, edit))
	var btn: UIButton = UIButton.new(btn_text, "secondary", "save")
	btn.size_flags_vertical = Control.SIZE_SHRINK_END
	btn.pressed.connect(cb)
	row.add_child(btn)
	_project_only_controls.append(btn)
	return row


func refresh_theme() -> void:
	for ctrl in _inputs:
		if ctrl != null:
			UIInputStyle.apply(ctrl)
	if evidence_rtl != null:
		evidence_rtl.add_theme_font_override("normal_font", UITheme.font("body"))
		evidence_rtl.add_theme_font_size_override("normal_font_size", UITheme.fsize())
		evidence_rtl.add_theme_color_override("default_color", UITheme.col("text_primary"))
	_style_cards()


static func _esc_bb(s: String) -> String:
	return s.replace("[", "[lb]").replace("]", "[rb]")


func _hex(key: String) -> String:
	return "#" + UITheme.col(key).to_html(false)


func _group_color(group: String) -> Color:
	if group == "":
		return UITheme.col("accent")
	var h: int = 0
	for ch in group:
		h = (h * 29 + ch.unicode_at(0)) % 360
	return Color.from_hsv(float(h) / 360.0, 0.5, 0.82 if not UITheme.is_light else 0.55)


func _entity_before(a: Dictionary, b: Dictionary, mode: int, is_location: bool) -> bool:
	var aid := str(a.get("id", ""))
	var bid := str(b.get("id", ""))
	if mode == SortMode.COUNT_DESC or mode == SortMode.COUNT_ASC:
		var ac := int(a.get("mention_count", 0) if is_location else _counts_map.get(aid, 0))
		var bc := int(b.get("mention_count", 0) if is_location else _counts_map.get(bid, 0))
		if ac != bc:
			return ac > bc if mode == SortMode.COUNT_DESC else ac < bc
	var order := str(a.get("display_name", aid)).naturalnocasecmp_to(str(b.get("display_name", bid)))
	if order == 0:
		return aid < bid
	return order > 0 if mode == SortMode.NAME_DESC else order < 0


func _build_cards() -> void:
	_characters.sort_custom(_entity_before.bind(_sort_picker.get_selected_id(), false))
	for ch in _cards_box.get_children():
		_cards_box.remove_child(ch)
		ch.queue_free()
	_card_buttons.clear()
	_max_count = 1
	for c in _characters:
		_max_count = maxi(_max_count, int(_counts_map.get(str(c.get("id", "")), 0)))
	if _characters.is_empty():
		_cards_box.add_child(UIEmptyState.new("users", "暂无登场人物", "在「章节」页生成章节时，工坊会自动识别人物。"))
		return
	for i in range(_characters.size()):
		var c: Dictionary = _characters[i]
		var idx: int = i
		var cid: String = str(c.get("id", ""))
		var grp: String = str(c.get("group", "")) if c.get("group") != null else ""
		var cnt: int = int(_counts_map.get(cid, 0))
		var accent: Color = _group_color(grp)

		var btn: Button = Button.new()
		btn.custom_minimum_size = Vector2(0, UITheme.px(64))
		btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		btn.focus_mode = Control.FOCUS_ALL
		btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		btn.set_meta("accent", accent)
		btn.pressed.connect(func() -> void:
			_on_item_selected(idx)
		)

		var row: HBoxContainer = HBoxContainer.new()
		row.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
		row.offset_left = UITheme.space(3)
		row.offset_right = -UITheme.space(3)
		row.add_theme_constant_override("separation", UITheme.space(3))
		row.mouse_filter = Control.MOUSE_FILTER_IGNORE
		btn.add_child(row)

		var seal: PanelContainer = PanelContainer.new()
		seal.custom_minimum_size = Vector2(UITheme.px(38), UITheme.px(38))
		seal.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		seal.mouse_filter = Control.MOUSE_FILTER_IGNORE
		seal.add_theme_stylebox_override("panel", UITheme.style_with("panel.plain", {
			"bg": accent, "radius": 999.0, "pad_h": 0.0, "pad_v": 0.0}))
		var seal_lbl: Label = Label.new()
		var dn: String = str(c.get("display_name", cid))
		seal_lbl.text = dn.substr(0, 1) if dn != "" else "?"
		seal_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		seal_lbl.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
		seal_lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
		seal_lbl.add_theme_font_override("font", UITheme.font("title", true))
		seal_lbl.add_theme_font_size_override("font_size", UITheme.fsize())
		seal_lbl.add_theme_color_override("font_color", Color.WHITE)
		seal.add_child(seal_lbl)
		row.add_child(seal)

		var col: VBoxContainer = VBoxContainer.new()
		col.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		col.alignment = BoxContainer.ALIGNMENT_CENTER
		col.add_theme_constant_override("separation", 2)
		col.mouse_filter = Control.MOUSE_FILTER_IGNORE
		row.add_child(col)
		var name_row: HBoxContainer = HBoxContainer.new()
		name_row.mouse_filter = Control.MOUSE_FILTER_IGNORE
		name_row.add_theme_constant_override("separation", UITheme.space(2))
		var nl: UILabel = UILabel.new(dn, "text_primary", "font_size_base", true)
		nl.mouse_filter = Control.MOUSE_FILTER_IGNORE
		name_row.add_child(nl)
		if grp != "":
			var gc: UIChip = UIChip.new(grp, "neutral")
			gc.mouse_filter = Control.MOUSE_FILTER_IGNORE
			name_row.add_child(gc)
		col.add_child(name_row)
		var bar: UIProgress = UIProgress.new()
		bar.custom_minimum_size = Vector2(0, UITheme.px(4))
		bar.value = float(cnt) / float(_max_count)
		bar.mouse_filter = Control.MOUSE_FILTER_IGNORE
		col.add_child(bar)
		var cnt_lbl: UILabel = UILabel.new("提及 %d 次" % cnt, "text_muted", "font_size_hud")
		cnt_lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
		col.add_child(cnt_lbl)

		_cards_box.add_child(btn)
		_card_buttons.append(btn)
	_style_cards()


func _style_cards() -> void:
	for i in range(_card_buttons.size()):
		var btn: Button = _card_buttons[i]
		var sel: bool = (i < _characters.size() and str(_characters[i].get("id", "")) == _selected_id)
		var accent: Color = btn.get_meta("accent", UITheme.col("accent"))
		var base: Dictionary = {"bg": UITheme.col("accent", 0.14) if sel else UITheme.col("bg_primary", 0.0),
			"border": accent, "border_width": 0.0, "bw_left": 4 if sel else 0, "pad_h": 0.0, "pad_v": 0.0}
		var hover: Dictionary = base.duplicate()
		if not sel:
			hover["bg"] = UITheme.col("text_primary", 0.06)
		btn.add_theme_stylebox_override("normal", UITheme.style_with("panel.plain", base))
		btn.add_theme_stylebox_override("hover", UITheme.style_with("panel.plain", hover))
		btn.add_theme_stylebox_override("pressed", UITheme.style_with("panel.plain", hover))
		btn.add_theme_stylebox_override("focus", UITheme.style("focus"))


func _mark_selected(index: int) -> void:
	if index >= 0 and index < _characters.size():
		_selected_id = str(_characters[index].get("id", ""))
		_style_cards()


func set_project(project_id: String) -> void:
	if _project_id == project_id:
		return
	_project_id = project_id
	_selected_id = ""
	_preview_cache.clear()
	new_char_edit.clear()
	review_btn.hide()
	set_entities_data({})
	if project_id.is_empty():
		set_load_message("请选择作品")
	else:
		_show_loading()


func set_load_message(message: String, loading: bool = false) -> void:
	_load_view.set_message(message, loading)
	info_label.visible = message == ""
	_views.visible = message == ""
	sub_tabs.visible = message == ""
	set_busy(_busy)


func begin_loading() -> void:
	invalidate_portrait_previews()
	_show_loading()


func _show_loading() -> void:
	set_load_message("正在加载人物与地点…", true)


func invalidate_portrait_previews() -> void:
	_preview_cache.clear()
	_set_portrait_texture(null)


func invalidate_character_portraits(character: String) -> void:
	for key: String in _preview_cache.keys():
		if key.begins_with(character + "/"):
			_preview_cache.erase(key)
	if is_visible_in_tree() and character == _selected_id:
		refresh_selected_portrait()


func refresh_selected_portrait() -> void:
	if not _viewing_preview and not _selected_id.is_empty():
		_request_or_apply_portrait(_selected_id, _preview_expr)


func set_entities_data(entities_resp: Dictionary) -> void:
	_characters.clear()
	_locations.clear()

	var eff: Dictionary = entities_resp.get("effective", {}) if typeof(entities_resp.get("effective")) == TYPE_DICTIONARY else {}
	_evidence_map = entities_resp.get("evidence_samples", {}) if typeof(entities_resp.get("evidence_samples")) == TYPE_DICTIONARY else {}
	_counts_map = entities_resp.get("mention_counts", {}) if typeof(entities_resp.get("mention_counts")) == TYPE_DICTIONARY else {}
	_overrides = entities_resp.get("overrides", []) if typeof(entities_resp.get("overrides")) == TYPE_ARRAY else []

	for c in eff.get("characters", []):
		if typeof(c) != TYPE_DICTIONARY:
			continue
		var cid: String = str(c.get("id", ""))
		if cid in ["", "char_unknown", "char_crowd"]:
			continue
		_characters.append(c.merged({"outfit_names": entities_resp.get("outfit_names", {}).get(cid, [])}))

	for loc in eff.get("locations", []):
		if typeof(loc) == TYPE_DICTIONARY:
			_locations.append(loc)

	_set_scope_view(entities_resp)
	if _viewing_preview:
		info_label.text = "本次试玩 · %d 位角色 · %d 处地点 · 只读" % [_characters.size(), _locations.size()]
	elif not bool(entities_resp.get("ready", false)):
		info_label.text = "尚未识别人物与地点"
	else:
		var scope: String = "已纳入作品的章节" if int(entities_resp.get("project_chapter_count", 0)) > 0 else "全书"
		info_label.text = "%s · %d 位角色 · %d 处地点" % [scope, _characters.size(), _locations.size()]

	_build_cards()
	_rebuild_overrides_pills()
	_rebuild_locations_cards()

	if not _characters.is_empty():
		var sel_idx: int = 0
		for i in range(_characters.size()):
			if str(_characters[i].get("id", "")) == _selected_id:
				sel_idx = i
				break
		_on_item_selected(sel_idx)
	else:
		_selected_id = ""
		_set_portrait_texture(null)
		_detail_title.text = "角色卷宗"
		name_edit.text = ""
		group_edit.text = ""
		aliases_edit.text = ""
		desc_edit.text = ""
		evidence_rtl.text = "[color=%s]暂无登场人物。[/color]" % _hex("text_muted")
		merge_target_opt.clear()
		_merge_ids.clear()
	set_load_message("")


func _set_scope_view(response: Dictionary) -> void:
	var active: String = str(response.get("preview_scope", ""))
	var previews: Array = response.get("preview_scopes", [])
	_viewing_preview = active != ""
	_scope_picker.clear()
	if bool(response.get("has_project_entities", false)):
		_scope_picker.add_item("已生成章节" if int(response.get("project_chapter_count", 0)) > 0 else "全书人物与地点")
		_scope_picker.set_item_metadata(0, "")
	for scope in previews:
		var scope_id: String = str(scope["id"])
		_scope_picker.add_item(str(scope["label"]))
		var idx: int = _scope_picker.item_count - 1
		_scope_picker.set_item_metadata(idx, scope_id)
		if scope_id == active:
			_scope_picker.select(idx)
	_scope_picker.visible = not previews.is_empty()
	_scope_picker.disabled = _scope_picker.item_count < 2
	for control in _project_only_controls:
		control.visible = not _viewing_preview
	for edit in [name_edit, group_edit, aliases_edit, desc_edit]:
		edit.editable = not _viewing_preview
	if _viewing_preview:
		_overrides = []


func _on_item_selected(index: int) -> void:
	if index < 0 or index >= _characters.size():
		return
	var c: Dictionary = _characters[index]
	_selected_id = str(c.get("id", ""))
	_style_cards()
	_detail_title.text = str(c.get("display_name", _selected_id))
	var names: Array = c.get("outfit_names", [])
	outfits.text = "管理造型 · %d" % names.size() if names else "管理造型"
	outfits.tooltip_text = "、".join(names)
	name_edit.text = str(c.get("display_name", ""))
	group_edit.text = str(c.get("group", "")) if c.get("group") != null else ""
	var desc_s: String = str(c.get("description", "")) if c.get("description") != null else ""
	var pers_s: String = str(c.get("persona", "")) if c.get("persona") != null else ""
	desc_edit.text = desc_s if desc_s != "" else pers_s

	var als: PackedStringArray = PackedStringArray()
	for a in c.get("aliases", []):
		als.append(str(a))
	aliases_edit.text = ", ".join(als)

	merge_target_opt.clear()
	_merge_ids.clear()
	for other in _characters:
		var oid: String = str(other.get("id", ""))
		if oid != _selected_id:
			merge_target_opt.add_item("%s [%s]" % [str(other.get("display_name", oid)), oid])
			_merge_ids.append(oid)

	if not _viewing_preview:
		_request_or_apply_portrait(_selected_id, _preview_expr)
	else:
		_set_portrait_texture(null)
	var samples: Array = _evidence_map.get(_selected_id, []) if typeof(_evidence_map.get(_selected_id)) == TYPE_ARRAY else []
	if samples.is_empty():
		evidence_rtl.text = "[color=%s]未在当前切分章节中检索到直呼其名的片段（可能为隐含叙事位或手动新增角色）。[/color]" % _hex("text_muted")
	else:
		var ev_lines: PackedStringArray = PackedStringArray()
		for sp in samples:
			if typeof(sp) != TYPE_DICTIONARY:
				continue
			var k_col: String = _hex("accent") if str(sp.get("kind", "")) == "quote" else _hex("text_primary")
			ev_lines.append("[color=%s][%s][/color]  [color=%s]%s[/color]" % [
				_hex("text_muted"), str(sp.get("segment_id", "")), k_col, _esc_bb(str(sp.get("text", "")))
			])
		evidence_rtl.text = "\n\n".join(ev_lines)


func _rebuild_overrides_pills() -> void:
	for ch in overrides_hbox.get_children():
		overrides_hbox.remove_child(ch)
		ch.queue_free()
	if _overrides.is_empty():
		return
	overrides_hbox.add_child(UITheme.label("已应用人工修正：", "text_muted", "font_size_hud"))
	for ov in _overrides:
		if typeof(ov) != TYPE_DICTIONARY:
			continue
		var oid: String = str(ov.get("id", ""))
		var op_s: String = str(ov.get("op", ""))
		var b: UIButton = UIButton.new("撤销 %s" % op_s, "ghost", "undo-2")
		b.font_key = "font_size_hud"
		b.tooltip_text = oid
		b.pressed.connect(func() -> void: override_deleted.emit(oid))
		overrides_hbox.add_child(b)


func _rebuild_locations_cards() -> void:
	_locations.sort_custom(_entity_before.bind(_location_sort_picker.get_selected_id(), true))
	for ch in locations_vbox.get_children():
		locations_vbox.remove_child(ch)
		ch.queue_free()
	if _locations.is_empty():
		locations_vbox.add_child(UIEmptyState.new("map-pin", "暂无舞台地点", "在「章节」页生成章节时，工坊会自动识别地点。"))
		return
	for loc in _locations:
		var card: UIPanel = UIPanel.new("card", {"pad_h": float(UITheme.space(5)), "pad_v": float(UITheme.space(3)), "bw_left": 4,
			"border": UITheme.col("accent", 0.6)})
		var vb: VBoxContainer = VBoxContainer.new()
		vb.add_theme_constant_override("separation", UITheme.space(1))
		card.add_child(vb)
		var head: HBoxContainer = HBoxContainer.new()
		head.add_theme_constant_override("separation", UITheme.space(2))
		head.add_child(UITheme.label(str(loc.get("display_name", "")), "text_primary", "font_size_base", true, "title"))
		head.add_child(UIChip.new("提及 %d 次" % int(loc.get("mention_count", 0)), "accent", "map-pin"))
		head.add_child(UIChip.new(str(loc.get("id", "")), "neutral"))
		vb.add_child(head)
		var als: Array = loc.get("aliases", []) if typeof(loc.get("aliases")) == TYPE_ARRAY else []
		if not als.is_empty():
			vb.add_child(UITheme.label("别称：" + ", ".join(PackedStringArray(als)), "text_muted", "font_size_hud"))
		var d_s: String = str(loc.get("description", ""))
		if d_s != "":
			var d_lbl: Label = UITheme.label(d_s, "text_primary", "font_size_base")
			d_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
			vb.add_child(d_lbl)
		locations_vbox.add_child(card)


func _on_add_character() -> void:
	var nm: String = new_char_edit.text.strip_edges()
	if nm == "":
		return
	new_char_edit.text = ""
	override_submitted.emit({"op": "add_character", "value": {"display_name": nm}})


func _on_save_identity() -> void:
	if _selected_id == "":
		return
	var nm: String = name_edit.text.strip_edges()
	if nm != "":
		override_submitted.emit({"op": "rename_character", "target": _selected_id, "value": nm})
	override_submitted.emit({"op": "set_character_field", "target": _selected_id, "field": "group", "value": group_edit.text.strip_edges()})


func _on_save_desc() -> void:
	if _selected_id == "":
		return
	override_submitted.emit({"op": "set_character_field", "target": _selected_id, "field": "description", "value": desc_edit.text.strip_edges()})


func _on_save_aliases() -> void:
	if _selected_id == "":
		return
	var out: Array[String] = []
	for part in aliases_edit.text.replace("，", ",").split(","):
		var s: String = part.strip_edges()
		if s != "":
			out.append(s)
	override_submitted.emit({"op": "set_alias", "target": _selected_id, "value": out})


func _on_merge_into_target() -> void:
	if _merge_btn.disabled or _selected_id == "" or merge_target_opt.selected < 0 or merge_target_opt.selected >= _merge_ids.size():
		return
	var master_id: String = _merge_ids[merge_target_opt.selected]
	override_submitted.emit({
		"op": "merge_characters",
		"target": master_id,
		"sources": [_selected_id],
	})

func set_busy(busy: bool) -> void:
	_busy = busy
	_merge_btn.disabled = busy or _merge_pending
	merge_target_opt.disabled = _merge_btn.disabled


func set_merge_pending(pending: bool) -> void:
	_merge_pending = pending
	_merge_btn.text = "合并中…" if pending else "并入"
	_merge_progress.indeterminate = pending
	_merge_progress.visible = pending
	set_busy(_busy)


func _request_or_apply_portrait(cid: String, expr: String) -> void:
	if cid == "":
		_set_portrait_texture(null)
		return
	var key: String = "%s/%s" % [cid, expr]
	if _preview_cache.has(key):
		_set_portrait_texture(_preview_cache[key])
	else:
		_set_portrait_texture(null, "载入中…")
		portrait_preview_requested.emit(cid, expr)


func set_portrait_preview(cid: String, expr: String, tex: Texture2D) -> void:
	_preview_cache["%s/%s" % [cid, expr]] = tex
	if cid == _selected_id and expr == _preview_expr and not _viewing_preview:
		_set_portrait_texture(tex)


func _set_portrait_texture(tex: Texture2D, message: String = "") -> void:
	_portrait_rect.texture = tex
	_portrait_view.disabled = tex == null
	_portrait_expr_lbl.text = message if not message.is_empty() else ("暂无立绘" if tex == null else "")
	for expression in PREVIEW_EXPRS:
		if tex != null and expression["id"] == _preview_expr:
			_portrait_expr_lbl.text = str(expression["label"])
			break


func _show_portrait_image() -> void:
	if _portrait_rect.texture != null:
		portrait_image_requested.emit("%s · %s" % [_detail_title.text, _portrait_expr_lbl.text], _portrait_rect.texture, "dark")
