extends Panel
## 大厅管理主题与扩展，从工坊的舞台特效页进入时可为该作品选择特效扩展。

signal back_requested
signal refresh_requested
signal map_toggled(enabled: bool)
signal theme_selected(theme_id: String)
signal fx_toggled(pack_id: String, enabled: bool)

const FxPreview = preload("res://scripts/workshop/fx_preview.gd")
const KIND_META: Array = [
	{"id": "theme", "label": "界面主题", "icon": "palette"},
	{"id": "fx", "label": "特效扩展", "icon": "sparkles"},
	{"id": "tools", "label": "功能插件", "icon": "puzzle"},
]
const KIND_HINT: Dictionary = {
	"theme": "更换本机界面外观。已制作的立绘和背景保持不变。",
	"fx": "扩展可替换舞台特效的外观。内置特效可在「素材库 → 舞台特效」中预览。",
	"tools": "设置保存在本机，对所有作品生效。",
}

var _packs: Dictionary = {}
var _kind: String = "theme"
var _has_project: bool = false
var _bg: ColorRect
var _back_btn: UIButton
var _heading: UILabel
var _side_panel: UIPanel
var _side: VBoxContainer
var _hint: Label
var _status: Label
var _result: Label
var _grid: GridContainer


func _init() -> void:
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	add_to_group(UITheme.GROUP)
	_build()


func _build() -> void:
	_bg = ColorRect.new()
	_bg.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_bg.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(_bg)
	var page_scroll := ScrollContainer.new()
	page_scroll.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	page_scroll.offset_left = 20; page_scroll.offset_top = 14; page_scroll.offset_right = -20; page_scroll.offset_bottom = -14
	page_scroll.follow_focus = true
	add_child(page_scroll)
	var root := VBoxContainer.new()
	root.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	root.size_flags_vertical = Control.SIZE_EXPAND_FILL
	root.add_theme_constant_override("separation", UITheme.space(3))
	page_scroll.add_child(root)

	var head: HFlowContainer = HFlowContainer.new()
	head.add_theme_constant_override("h_separation", UITheme.space(3))
	head.add_theme_constant_override("v_separation", UITheme.space(2))
	root.add_child(head)
	_back_btn = UIButton.new("大厅", "ghost", "home")
	_back_btn.pressed.connect(func() -> void: back_requested.emit())
	head.add_child(_back_btn)
	_heading = UILabel.new("主题与扩展", "text_primary", "font_size_title", true, "title")
	head.add_child(_heading)
	resized.connect(func() -> void:
		_heading.size_key = "font_size_name" if size.x < UITheme.px(700) else "font_size_title"
		_heading.refresh_theme()
	)
	var sp: Control = Control.new()
	sp.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	head.add_child(sp)
	var refresh: UIButton = UIButton.new("", "icon", "refresh-cw")
	refresh.pressed.connect(func() -> void: refresh_requested.emit())
	head.add_child(refresh)

	var main: HBoxContainer = HBoxContainer.new()
	main.size_flags_vertical = Control.SIZE_EXPAND_FILL
	main.custom_minimum_size.y = UITheme.px(150)
	main.add_theme_constant_override("separation", UITheme.space(3))
	root.add_child(main)

	_side_panel = UIPanel.new("card", {"pad_h": float(UITheme.space(3)), "pad_v": float(UITheme.space(3))})
	_side_panel.custom_minimum_size = Vector2(UITheme.px(220), 0)
	main.add_child(_side_panel)
	var side_scroll: ScrollContainer = ScrollContainer.new()
	side_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	side_scroll.follow_focus = true
	_side_panel.add_child(side_scroll)
	_side = VBoxContainer.new()
	_side.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_side.add_theme_constant_override("separation", UITheme.space(1))
	side_scroll.add_child(_side)

	var right: VBoxContainer = VBoxContainer.new()
	right.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	right.add_theme_constant_override("separation", UITheme.space(3))
	main.add_child(right)
	_hint = UITheme.label("", "text_muted", "font_size_hud")
	_hint.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	right.add_child(_hint)
	_status = UITheme.label("", "text_muted", "font_size_hud")
	_status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	right.add_child(_status)
	_result = UITheme.label("", "text_muted", "font_size_hud")
	_result.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	right.add_child(_result)
	var scroll: ScrollContainer = ScrollContainer.new()
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.follow_focus = true
	right.add_child(scroll)
	_grid = GridContainer.new()
	_grid.columns = 3
	_grid.size_flags_vertical = Control.SIZE_SHRINK_BEGIN
	_grid.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_grid.add_theme_constant_override("h_separation", UITheme.space(3))
	_grid.add_theme_constant_override("v_separation", UITheme.space(3))
	scroll.add_child(_grid)
	_render()


func set_back_target(label: String, icon_name: String = "home") -> void:
	if _back_btn != null:
		_back_btn.text = label
		_back_btn.icon_name = icon_name


func select_kind(kind: String) -> void:
	if kind == "tools" and not WorkshopPages.EXPLORATION_ENABLED:
		return
	if _kind != kind and KIND_HINT.has(kind):
		_kind = kind
		_render()


func set_packs(resp: Dictionary, has_project: bool) -> void:
	_packs = resp.duplicate()
	_packs["fx"] = _rows("fx").filter(func(row: Variant) -> bool: return row is Dictionary and not row.get("playback_only", false))
	_has_project = has_project
	_heading.text = "选择特效扩展" if has_project else "主题与扩展"
	_side_panel.visible = not has_project
	if has_project:
		_kind = "fx"
	_render()


func show_result(res: Dictionary) -> void:
	_result.visible = int(res.get("_status", 0)) != 200
	_result.text = "操作失败：" + str(res.get("error", "请重试"))
	_result.add_theme_color_override("font_color", UITheme.col("danger"))


func _rows(kind: String) -> Array:
	var raw: Variant = _packs.get(kind, [])
	return (raw as Array) if typeof(raw) == TYPE_ARRAY else []


func _render() -> void:
	if _side == null:
		return
	for child in _side.get_children():
		_side.remove_child(child)
		child.queue_free()
	_side.add_child(UITheme.label("分类", "text_muted", "font_size_hud"))
	for m in KIND_META:
		var id: String = str(m["id"])
		if id == "tools" and not WorkshopPages.EXPLORATION_ENABLED:
			continue
		var btn: UIButton = UIButton.new("%s  %d" % [str(m["label"]), _rows(id).size()], "primary" if id == _kind else "ghost", str(m["icon"]))
		btn.alignment = HORIZONTAL_ALIGNMENT_LEFT
		btn.pressed.connect(select_kind.bind(id))
		_side.add_child(btn)
	_hint.text = str(KIND_HINT.get(_kind, ""))
	_result.hide()
	_status.text = "选择随本作品导出的特效扩展。" if _has_project else "在工坊「素材 → 舞台特效 → 选择特效扩展」中为作品启用扩展。"
	_status.visible = _kind == "fx"
	for child in _grid.get_children():
		_grid.remove_child(child)
		child.queue_free()
	var rows: Array = _rows(_kind)
	if rows.is_empty():
		_grid.columns = 1
		if _kind == "fx":
			_grid.add_child(UIEmptyState.new("sparkles", "尚未安装特效扩展", "内置特效已可用。将带 fx.json 的扩展文件夹放入 plugins/fx 后刷新。"))
		else:
			_grid.add_child(UIEmptyState.new("package", "此分类暂无可用内容"))
		return
	_grid.columns = 1 if _kind == "tools" else mini(3, rows.size())
	for row in rows:
		if typeof(row) == TYPE_DICTIONARY:
			_grid.add_child(_make_card(row))


func _make_card(row: Dictionary) -> Control:
	var panel: UIPanel = UIPanel.new("card", {"pad_h": float(UITheme.space(3)), "pad_v": float(UITheme.space(3))})
	panel.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	var col: VBoxContainer = VBoxContainer.new()
	col.add_theme_constant_override("separation", UITheme.space(2))
	panel.add_child(col)
	var pack_id: String = str(row.get("id", ""))
	var valid: bool = bool(row.get("valid", false))
	var in_plan: bool = row.get("in_plan") == true
	var head: HBoxContainer = HBoxContainer.new()
	head.add_theme_constant_override("separation", UITheme.space(2))
	col.add_child(head)
	var name_lbl: Label = UITheme.label(str(row.get("name", pack_id)), "text_primary", "font_size_base", true, "title")
	name_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	name_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	head.add_child(name_lbl)
	if _kind == "tools":
		var toggle := UIToggle.new(in_plan)
		toggle.disabled = not valid
		toggle.tooltip_text = "探索底图" if valid else "未找到可用的探索地图插件"
		toggle.toggled.connect(func(on: bool) -> void:
			row["in_plan"] = on
			map_toggled.emit(on)
		)
		head.add_child(toggle)
	if _kind == "fx" and _has_project:
		var tg: UIToggle = UIToggle.new(in_plan)
		tg.disabled = not valid
		tg.accessibility_name = "为本作品启用" + name_lbl.text
		tg.toggled.connect(func(on: bool) -> void: fx_toggled.emit(pack_id, on))
		head.add_child(tg)
	var chips: HBoxContainer = HBoxContainer.new()
	chips.add_theme_constant_override("separation", UITheme.space(2))
	col.add_child(chips)
	if bool(row.get("has_script", false)):
		chips.add_child(UIChip.new("含脚本", "warning"))
	else:
		chips.add_child(UIChip.new("纯内容", "success"))
	chips.add_child(UIChip.new("v" + str(row.get("version", "1.0.0")), "neutral"))
	if not valid:
		chips.add_child(UIChip.new("未通过校验", "danger"))
	elif in_plan and _kind != "tools":
		chips.add_child(UIChip.new("当前启用" if _kind == "theme" else "本作品使用", "info"))
	var detail: Label = UITheme.label(_detail_text(row), "text_muted", "font_size_hud")
	detail.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	col.add_child(detail)
	for key in ["errors", "warnings"]:
		var items: Variant = row.get(key, [])
		if typeof(items) == TYPE_ARRAY:
			for item in items:
				var note: Label = UITheme.label(str(item), "danger" if key == "errors" else "warning", "font_size_hud")
				note.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
				col.add_child(note)
	if _kind == "theme":
		var t_btn: UIButton = UIButton.new("当前主题" if in_plan else "切换为此主题", "ghost" if in_plan else "primary", "palette")
		t_btn.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
		t_btn.disabled = (not valid) or in_plan
		t_btn.pressed.connect(func() -> void: theme_selected.emit(pack_id))
		col.add_child(t_btn)
	elif _kind == "fx":
		var spacer := Control.new()
		spacer.size_flags_vertical = Control.SIZE_EXPAND_FILL
		col.add_child(spacer)
		var preview := UIButton.new("预览扩展", "secondary", "play")
		preview.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
		preview.disabled = not valid or not FxPreview.has_effects(row)
		preview.pressed.connect(func() -> void:
			var dialog: UIModal = FxPreview.new(row)
			add_child(dialog)
			dialog.restore_focus_on_close(preview)
			dialog.closed.connect(dialog.queue_free)
			dialog.open()
		)
		col.add_child(preview)
	return panel


func _detail_text(row: Dictionary) -> String:
	match _kind:
		"fx":
			var names := PackedStringArray()
			for effect in row.get("covers", []) + row.get("transition_masks", []):
				names.append(FxPreview.effect_label(effect))
			return "覆盖特效：" + ("、".join(names) if not names.is_empty() else "无")
		"theme":
			var app_cn: String = "深色" if str(row.get("appearance", "dark")) == "dark" else "浅色"
			var author_txt: String = str(row.get("author", ""))
			return "外观：%s%s" % [app_cn, (" · 作者：" + author_txt) if author_txt != "" else ""]
	return str(row.get("description", ""))


func refresh_theme() -> void:
	if _bg == null:
		return
	_bg.color = UITheme.col("bg_primary")
	_render()
