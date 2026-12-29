extends VBoxContainer
## 素材页的背景、剧情 CG、音乐与配音子页。
## 背景以地点为单位：同一地点的“时辰 × 天气”组合折叠为一行，时辰由运行时调色、天气由叠加层实现；
## 音乐以主题曲目为单位，环境音与音效单独成组、只走素材库与占位合成。
## 只做展示与事件转发；来源状态、覆盖率、单位说明均由服务端给出，未知状态按字面显示。

signal library_select_requested(scope: Dictionary)
signal background_editor_requested(location: String, location_name: String)
signal background_batch_requested(locations: Array)

const STATE_META: Dictionary = {
	"lib": ["库命中", "success"], "gen": ["已生成", "info"], "placeholder": ["占位", "neutral"],
	"pinned": ["已锁定", "accent"], "missing": ["缺失", "warning"], "unused": ["未用到", "neutral"],
}
const TIME_CN: Dictionary = {
	"dawn": "晨", "morning": "上午", "noon": "正午", "afternoon": "下午", "dusk": "黄昏",
	"night": "夜", "unknown": "不限",
}
const MOOD_CN: Dictionary = {
	"calm": "平静", "warm": "温暖", "melancholy": "忧郁", "tense": "紧张", "danger": "危险",
	"serious": "严肃", "solemn": "庄重", "joyful": "欢快", "comic": "诙谐", "quirky": "古怪",
	"mysterious": "神秘", "legend": "传奇", "ancient": "古意", "hope": "希望", "dawn": "黎明",
}
const TEMPO_CN: Dictionary = {"slow": "缓", "mid": "中", "fast": "急"}

var _mode: String = "background"
var _data: Dictionary = {}
var _body: VBoxContainer


func _init() -> void:
	add_theme_constant_override("separation", UITheme.space(3))
	size_flags_vertical = Control.SIZE_EXPAND_FILL
	add_to_group(UITheme.GROUP)
	_body = VBoxContainer.new()
	_body.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_body.add_theme_constant_override("separation", UITheme.space(3))
	add_child(_body)


func show_mode(mode: String, data: Dictionary) -> void:
	_mode = mode
	_data = data
	_render()


func _render() -> void:
	for child in _body.get_children():
		_body.remove_child(child)
		child.queue_free()
	if _mode == "music":
		_render_music()
	elif _mode == "voice":
		var choose: UIButton = UIButton.new("选择台词", "primary", "mic")
		choose.pressed.connect(func() -> void: library_select_requested.emit({"kind": "voice", "title": "选择配音台词"}))
		_body.add_child(choose)
	else:
		_render_backgrounds()


func _scroll_list() -> VBoxContainer:
	var scroll: ScrollContainer = ScrollContainer.new()
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.custom_minimum_size.y = UITheme.px(96)
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	scroll.follow_focus = true
	_body.add_child(scroll)
	var box: VBoxContainer = VBoxContainer.new()
	box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	box.add_theme_constant_override("separation", UITheme.space(1))
	scroll.add_child(box)
	return box


func _state_chip(state: String) -> Control:
	var meta: Array = STATE_META.get(state, [state, "neutral"])
	var chip: UIChip = UIChip.new(str(meta[0]), str(meta[1]))
	chip.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	return chip


func _render_backgrounds() -> void:
	var is_cg := _mode == "cg"
	var rows: Variant = [] if is_cg else _data.get("backgrounds", [])
	var list: Array = (rows as Array).duplicate() if typeof(rows) == TYPE_ARRAY else []
	for art in _data.get("illustrations", []):
		if (art.get("kind") == "cg") == is_cg:
			list.append(art)
	if list.is_empty():
		if is_cg:
			_body.add_child(UIEmptyState.new("image", "暂无剧情 CG", "当前章节没有标记名场面。生成更多章节后可在这里查看。"))
		else:
			_body.add_child(UIEmptyState.new("image", "还没有背景需求", "先在“章节”页生成故事包，地点会出现在这里。"))
		return
	var picked: Array[String] = []
	var actions := HFlowContainer.new()
	_body.add_child(actions)
	var batch := UIButton.new("批量生成 (0)", "primary", "sparkles")
	batch.disabled = true
	batch.pressed.connect(func() -> void: background_batch_requested.emit(picked.duplicate()))
	actions.add_child(batch)
	actions.add_child(UITheme.label("每个勾选地点生成 1 张候选，前往「查看 / 生成」选用。", "text_muted", "font_size_hud"))
	actions.visible = not rows.is_empty()
	var box: VBoxContainer = _scroll_list()
	for r in list:
		if typeof(r) != TYPE_DICTIONARY:
			continue
		var panel: UIPanel = UIPanel.new("inset", {"pad_h": float(UITheme.space(3)), "pad_v": float(UITheme.space(2))})
		var row := HFlowContainer.new()
		row.alignment = FlowContainer.ALIGNMENT_END
		row.add_theme_constant_override("h_separation", UITheme.space(3))
		row.add_theme_constant_override("v_separation", UITheme.space(2))
		panel.add_child(row)
		var name_lbl: Label = UITheme.label(str(r.get("name", r.get("location", ""))), "text_primary", "font_size_base", true)
		name_lbl.custom_minimum_size = Vector2(UITheme.px(160), 0)
		name_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
		var location: String = str(r.get("location", ""))
		if r.get("kind", "background") == "background":
			var check := CheckBox.new()
			check.disabled = bool(r.get("locked", false))
			check.tooltip_text = "地点已锁定" if check.disabled else "批量生成 · " + name_lbl.text
			check.toggled.connect(func(on: bool) -> void:
				if on:
					picked.append(location)
				else:
					picked.erase(location)
				batch.disabled = picked.is_empty()
				batch.text = "批量生成 (%d)" % picked.size()
				var price := float(_data.get("image_unit_price", 0))
				if price > 0 and not picked.is_empty():
					batch.text += " · 预计 %.2f 元" % (price * picked.size())
			)
			row.add_child(check)
		row.add_child(name_lbl)
		row.add_child(_state_chip(str(r.get("state", "missing"))))
		if bool(r.get("pending", false)):
			row.add_child(UIChip.new("待应用", "warning"))
		if bool(r.get("is_style_reference", false)):
			row.add_child(UIChip.new("画风参考", "accent"))
		var combos: Variant = r.get("combos", [])
		var parts: PackedStringArray = PackedStringArray()
		if typeof(combos) == TYPE_ARRAY:
			for c in combos:
				if typeof(c) == TYPE_DICTIONARY:
					var tod: String = str(c.get("time_of_day", "unknown"))
					parts.append("%s·%s" % [str(TIME_CN.get(tod, tod)), str((STATE_META.get(str(c.get("state", "")), [str(c.get("state", ""))]) as Array)[0])])
		var detail: Label = UITheme.label("；".join(parts), "text_muted", "font_size_hud")
		detail.custom_minimum_size.x = UITheme.px(120) if not parts.is_empty() else 0
		detail.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		detail.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		row.add_child(detail)
		var buttons := HBoxContainer.new()
		buttons.add_theme_constant_override("separation", UITheme.space(2))
		if r.get("kind", "background") == "background":
			row.add_child(UILabel.new("%d 种组合" % int(r.get("combo_count", 0)), "text_muted", "font_size_hud"))
			_add_picker(buttons, "background", str(r.get("location", "")), name_lbl.text)
		elif is_cg:
			var names := PackedStringArray()
			for member in r.get("cast", []):
				names.append(str(member.name))
			detail.text = "、".join(names) if not names.is_empty() else "未标注登场角色"
			detail.text += "\n" + str(r.get("prompt", ""))
			detail.tooltip_text = detail.text
			detail.max_lines_visible = 4
			detail.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
		else:
			detail.text = "1∶1 特写"
		var editor := UIButton.new("查看 / 生成", "secondary", "image")
		editor.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		editor.pressed.connect(background_editor_requested.emit.bind(location, name_lbl.text))
		buttons.add_child(editor)
		row.add_child(buttons)
		box.add_child(panel)


func _tag_cn(tag: String) -> String:
	var parts: PackedStringArray = tag.split("_")
	var head: String = str(MOOD_CN.get(parts[0], parts[0]))
	if parts.size() > 1:
		return "%s·%s" % [head, str(TEMPO_CN.get(parts[1], parts[1]))]
	return head


func _render_music() -> void:
	var music: Variant = _data.get("music", {})
	var groups: Dictionary = (music as Dictionary) if typeof(music) == TYPE_DICTIONARY else {}
	var total: int = 0
	for k in ["bgm", "ambient", "sfx"]:
		total += (groups.get(k, []) as Array).size() if typeof(groups.get(k, [])) == TYPE_ARRAY else 0
	if total == 0:
		_body.add_child(UIEmptyState.new("music", "还没有音乐需求", "先在“章节”页生成故事包。"))
		return
	var box: VBoxContainer = _scroll_list()
	for section in [["bgm", "主题曲目"], ["ambient", "环境音"], ["sfx", "音效"]]:
		var rows: Variant = groups.get(section[0], [])
		if typeof(rows) != TYPE_ARRAY or (rows as Array).is_empty():
			continue
		box.add_child(UITheme.label("%s（%d）" % [section[1], (rows as Array).size()], "text_muted", "font_size_hud"))
		for r in rows:
			if typeof(r) != TYPE_DICTIONARY:
				continue
			var panel: UIPanel = UIPanel.new("inset", {"pad_h": float(UITheme.space(3)), "pad_v": float(UITheme.space(1.5))})
			var row := HFlowContainer.new()
			row.add_theme_constant_override("h_separation", UITheme.space(3))
			row.add_theme_constant_override("v_separation", UITheme.space(2))
			panel.add_child(row)
			var tag: String = str(r.get("tag", ""))
			var display_name: String = _tag_cn(tag) if section[0] == "bgm" else str(r.get("name", tag))
			var title: Label = UITheme.label(display_name, "text_primary", "font_size_base")
			title.custom_minimum_size = Vector2(UITheme.px(140), 0)
			title.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
			row.add_child(title)
			var code: Label = UITheme.label(tag, "text_muted", "font_size_hud")
			if int(r.get("count", 1)) > 1:
				code.text += ("  ·  %d 条轮换" if section[0] == "sfx" else "  ·  %d 首轮换") % int(r["count"])
			code.custom_minimum_size.x = UITheme.px(140)
			code.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			code.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
			row.add_child(code)
			row.add_child(_state_chip(str(r.get("state", "missing"))))
			var kind: String = section[0]
			_add_picker(row, kind, tag if kind == "bgm" else str(r.get("asset_id", "")), title.text)
			box.add_child(panel)


func _add_picker(row: Container, kind: String, target: String, title: String) -> void:
	var choose: UIButton = UIButton.new("从库选用", "secondary", "folder-open")
	choose.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	choose.pressed.connect(func() -> void: library_select_requested.emit({"kind": kind, "target": target, "title": title}))
	row.add_child(choose)


func refresh_theme() -> void:
	_render()
