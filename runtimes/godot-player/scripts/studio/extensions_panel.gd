class_name StudioExtensionsPanel
extends HBoxContainer
## 步骤 ④：工坊扩展工具（自动渲染 studio_tools 表单并运行）+ 已挂载生态总览（主题 / 特效 / 插件 / Mod 卡片）。

signal run_tool_requested(tool_id: String, params: Dictionary)

var tools_list: Object
var tool_desc_lbl: Label
var params_grid: VBoxContainer
var run_tool_btn: UIButton
var result_rtl: RichTextLabel
var registry_rtl: RichTextLabel

var _tools: Array = []
var _selected_tool_id: String = ""
var _param_controls: Dictionary = {}
var _tool_box: VBoxContainer
var _tool_buttons: Array[Button] = []
var _registry_box: VBoxContainer
var _tool_title: Label
var _inputs: Array[Control] = []
var _last_plugins: Dictionary = {}
var _selected_idx: int = -1


class _ListFacade extends RefCounted:
	var _owner: Object
	var item_count: int:
		get:
			return (_owner.get("_tools") as Array).size()

	func _init(owner: Object) -> void:
		_owner = owner

	func select(index: int) -> void:
		_owner.call("_mark_tool", index)

	func clear() -> void:
		pass


func _init() -> void:
	size_flags_horizontal = Control.SIZE_EXPAND_FILL
	size_flags_vertical = Control.SIZE_EXPAND_FILL
	add_theme_constant_override("separation", UITheme.space(3))
	add_to_group(UITheme.GROUP)
	tools_list = _ListFacade.new(self)
	_build_ui()


func _build_ui() -> void:
	var left_card: UIPanel = UIPanel.new("card", {"pad_h": float(UITheme.space(4)), "pad_v": float(UITheme.space(3))})
	left_card.custom_minimum_size = Vector2(UITheme.px(540), 0)
	add_child(left_card)
	var lv: VBoxContainer = VBoxContainer.new()
	lv.add_theme_constant_override("separation", UITheme.space(3))
	left_card.add_child(lv)

	lv.add_child(UITheme.label("工坊扩展工具", "text_primary", "font_size_base", true, "title"))
	lv.add_child(UITheme.label("来自 plugins/studio_tools/，对当前作品运行。", "text_muted", "font_size_hud"))

	_tool_box = VBoxContainer.new()
	_tool_box.add_theme_constant_override("separation", UITheme.space(1))
	lv.add_child(_tool_box)

	tool_desc_lbl = UITheme.label("", "text_muted", "font_size_base")
	tool_desc_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	lv.add_child(tool_desc_lbl)

	params_grid = VBoxContainer.new()
	params_grid.add_theme_constant_override("separation", UITheme.space(2))
	lv.add_child(params_grid)

	run_tool_btn = UIButton.new("对当前作品运行", "primary", "rocket")
	run_tool_btn.disabled = true
	run_tool_btn.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
	run_tool_btn.pressed.connect(_on_run_pressed)
	lv.add_child(run_tool_btn)

	var res_box: UIPanel = UIPanel.new("inset", {"pad_h": float(UITheme.space(4)), "pad_v": float(UITheme.space(3))})
	res_box.size_flags_vertical = Control.SIZE_EXPAND_FILL
	lv.add_child(res_box)
	result_rtl = RichTextLabel.new()
	result_rtl.bbcode_enabled = true
	result_rtl.selection_enabled = true
	result_rtl.size_flags_vertical = Control.SIZE_EXPAND_FILL
	result_rtl.add_theme_stylebox_override("normal", StyleBoxEmpty.new())
	res_box.add_child(result_rtl)

	var right_card: UIPanel = UIPanel.new("card", {"pad_h": float(UITheme.space(4)), "pad_v": float(UITheme.space(3))})
	right_card.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	add_child(right_card)
	var rv: VBoxContainer = VBoxContainer.new()
	rv.add_theme_constant_override("separation", UITheme.space(2))
	right_card.add_child(rv)
	rv.add_child(UITheme.label("已挂载生态", "text_primary", "font_size_base", true, "title"))
	var rscroll: ScrollContainer = ScrollContainer.new()
	rscroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	rscroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	rv.add_child(rscroll)
	_registry_box = VBoxContainer.new()
	_registry_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_registry_box.add_theme_constant_override("separation", UITheme.space(2))
	rscroll.add_child(_registry_box)
	registry_rtl = RichTextLabel.new()
	registry_rtl.visible = false
	add_child(registry_rtl)
	_set_result_placeholder("选择上方工具并运行，输出结果将显示在此处。")
	refresh_theme()


func refresh_theme() -> void:
	for ctrl in _inputs:
		if ctrl != null and is_instance_valid(ctrl):
			UIInputStyle.apply(ctrl)
	if result_rtl != null:
		result_rtl.add_theme_font_override("normal_font", UITheme.font("body"))
		result_rtl.add_theme_font_override("mono_font", UITheme.font("mono"))
		result_rtl.add_theme_font_size_override("normal_font_size", UITheme.fsize())
		result_rtl.add_theme_color_override("default_color", UITheme.col("text_primary"))
	_style_tool_buttons()


func _set_result_placeholder(msg: String) -> void:
	result_rtl.text = "[color=#%s]%s[/color]" % [UITheme.col("text_muted").to_html(false), msg]


func _mark_tool(index: int) -> void:
	_selected_idx = index
	_style_tool_buttons()


func _style_tool_buttons() -> void:
	for i in range(_tool_buttons.size()):
		var btn: Button = _tool_buttons[i]
		var sel: bool = (i == _selected_idx)
		var base: Dictionary = {"bg": UITheme.col("accent", 0.14) if sel else UITheme.col("bg_primary", 0.4),
			"border": UITheme.col("accent") if sel else UITheme.col("border"), "border_width": 1.0, "bw_left": 4 if sel else 1,
			"pad_h": float(UITheme.space(4)), "pad_v": float(UITheme.space(2.5))}
		var hover: Dictionary = base.duplicate()
		hover["border"] = UITheme.col("accent")
		btn.add_theme_stylebox_override("normal", UITheme.style_with("panel.inset", base))
		btn.add_theme_stylebox_override("hover", UITheme.style_with("panel.inset", hover))
		btn.add_theme_stylebox_override("pressed", UITheme.style_with("panel.inset", hover))
		btn.add_theme_stylebox_override("focus", UITheme.style("focus"))
		btn.add_theme_color_override("font_color", UITheme.col("text_primary"))
		btn.add_theme_color_override("font_hover_color", UITheme.col("text_primary"))
		btn.add_theme_font_override("font", UITheme.font("body", sel))
		btn.add_theme_font_size_override("font_size", UITheme.fsize())


func _registry_section(title: String, icon_name: String, entries: Array) -> void:
	var head: HBoxContainer = HBoxContainer.new()
	head.add_theme_constant_override("separation", UITheme.space(2))
	head.add_child(UIIcon.new(icon_name, "accent", 18))
	head.add_child(UITheme.label("%s（%d）" % [title, entries.size()], "text_primary", "font_size_base", true))
	_registry_box.add_child(head)
	if entries.is_empty():
		_registry_box.add_child(UITheme.label("暂无", "text_muted", "font_size_hud"))
		return
	for e in entries:
		if typeof(e) != TYPE_DICTIONARY:
			continue
		var ok: bool = bool(e.get("valid", true))
		var card: UIPanel = UIPanel.new("inset", {"pad_h": float(UITheme.space(3)), "pad_v": float(UITheme.space(2)),
			"bw_left": 3, "border": UITheme.col("success" if ok else "danger", 0.8)})
		var row: HBoxContainer = HBoxContainer.new()
		row.add_theme_constant_override("separation", UITheme.space(2))
		card.add_child(row)
		var col: VBoxContainer = VBoxContainer.new()
		col.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		col.add_theme_constant_override("separation", 0)
		col.add_child(UITheme.label(str(e.get("name", e.get("id", ""))), "text_primary", "font_size_base", true))
		var desc: String = str(e.get("description", ""))
		var meta: String = "id: %s" % str(e.get("id", ""))
		var warn_list: Array = e.get("warnings", []) if typeof(e.get("warnings")) == TYPE_ARRAY else []
		col.add_child(UITheme.label(desc if desc != "" else meta, "text_muted", "font_size_hud"))
		row.add_child(col)
		row.add_child(UIChip.new("就绪" if ok else "异常", "success" if ok else "danger"))
		if ok and not warn_list.is_empty():
			var wc: UIChip = UIChip.new("%d 条提示" % warn_list.size(), "warning", "alert-triangle")
			wc.tooltip_text = "\n".join(PackedStringArray(warn_list))
			row.add_child(wc)
		_registry_box.add_child(card)


func set_plugins_data(plug_resp: Dictionary) -> void:
	_last_plugins = plug_resp
	_tools.clear()
	for ch in _tool_box.get_children():
		ch.queue_free()
	_tool_buttons.clear()
	for t in plug_resp.get("studio_tools", []):
		if typeof(t) == TYPE_DICTIONARY and bool(t.get("valid", false)):
			_tools.append(t)
	for i in range(_tools.size()):
		var t: Dictionary = _tools[i]
		var idx: int = i
		var btn: Button = Button.new()
		btn.text = "%s   v%s" % [str(t.get("name", t.get("id", ""))), str(t.get("version", "1.0"))]
		btn.alignment = HORIZONTAL_ALIGNMENT_LEFT
		btn.icon = UITheme.icon("wand-sparkles", UITheme.col("accent"), UITheme.px(18))
		btn.focus_mode = Control.FOCUS_ALL
		btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		btn.pressed.connect(func() -> void:
			_on_tool_selected(idx)
		)
		_tool_box.add_child(btn)
		_tool_buttons.append(btn)

	if not _tools.is_empty():
		_on_tool_selected(maxi(0, mini(_selected_idx, _tools.size() - 1)))
	else:
		_selected_tool_id = ""
		run_tool_btn.disabled = true
		tool_desc_lbl.text = "未检测到工坊扩展工具。"
		_tool_box.add_child(UIEmptyState.new("wand-sparkles", "没有扩展工具", "将工具放入 plugins/studio_tools/ 后重启即可出现。"))

	for ch in _registry_box.get_children():
		ch.queue_free()
	_registry_section("界面主题", "palette", plug_resp.get("themes", []))
	_registry_section("特效包", "sparkles", plug_resp.get("fx_packs", []))
	_registry_section("客户端功能插件", "puzzle", plug_resp.get("addons", []))
	_registry_section("玩家侧数据 Mod", "package", plug_resp.get("mods", []))
	_style_tool_buttons()


func show_tool_result(res: Dictionary) -> void:
	var ok_hex: String = UITheme.col("success").to_html(false)
	result_rtl.text = "[color=#%s][b]扩展工具执行成功[/b][/color]\n%s" % [ok_hex, JSON.stringify(res, "  ")]


func _on_tool_selected(idx: int) -> void:
	if idx < 0 or idx >= _tools.size():
		return
	_selected_idx = idx
	var t: Dictionary = _tools[idx]
	_selected_tool_id = str(t.get("id", ""))
	tool_desc_lbl.text = str(t.get("description", ""))
	run_tool_btn.disabled = (_selected_tool_id == "")
	_style_tool_buttons()

	for ch in params_grid.get_children():
		ch.queue_free()
	_param_controls.clear()
	_inputs.clear()

	for p in t.get("params", []):
		if typeof(p) != TYPE_DICTIONARY:
			continue
		var pname: String = str(p.get("name", ""))
		var ptype: String = str(p.get("type", "string"))
		var label_txt: String = str(p.get("label", pname))
		if ptype == "bool":
			var tog: UIToggle = UIToggle.new(bool(p.get("default", false)))
			var row: HBoxContainer = HBoxContainer.new()
			row.add_theme_constant_override("separation", UITheme.space(3))
			row.add_child(tog)
			row.add_child(UITheme.label(label_txt, "text_primary", "font_size_base"))
			params_grid.add_child(row)
			_param_controls[pname] = tog
		elif ptype == "int":
			var sp: SpinBox = SpinBox.new()
			sp.min_value = 1
			sp.max_value = 2000
			sp.step = 1
			sp.value = float(p.get("default", 10))
			params_grid.add_child(UIField.new(label_txt, sp))
			_param_controls[pname] = sp
			_inputs.append(sp)
		else:
			var le: LineEdit = UIField.line("", str(p.get("default", "")))
			params_grid.add_child(UIField.new(label_txt, le))
			_param_controls[pname] = le
			_inputs.append(le)
	for ctrl in _inputs:
		UIInputStyle.apply(ctrl)


func _on_run_pressed() -> void:
	if _selected_tool_id == "":
		return
	var out: Dictionary = {}
	for k in _param_controls.keys():
		var c: Control = _param_controls[k]
		if c is UIToggle:
			out[str(k)] = (c as UIToggle).button_pressed
		elif c is SpinBox:
			out[str(k)] = int((c as SpinBox).value)
		elif c is LineEdit:
			out[str(k)] = (c as LineEdit).text
	run_tool_requested.emit(_selected_tool_id, out)
