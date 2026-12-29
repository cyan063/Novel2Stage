extends VBoxContainer
## 章节与生成台：选择章节、预估费用、生成所选章节。
## 只消费守护进程返回的章节状态与预估，未知状态按原样展示。

signal generate_requested(indices: Array, force: bool)
signal trial_requested(indices: Array)
signal open_settings_requested
signal estimate_requested(indices: Array)
signal play_requested(pack_dir: String, scene_id: String)
signal fill_visuals_requested(subpage: String)

const LoadingView = preload("res://scripts/ui/ui_workshop_loading.gd")
const STATE_TEXT: Dictionary = {
	"none": ["未生成", "neutral"],
	"queued": ["排队中", "info"],
	"running": ["生成中", "accent"],
	"done": ["已生成", "success"],
	"warn": ["有待确认", "warning"],
	"failed": ["失败", "danger"],
}

var summary_lbl: Label
var scale_lbl: Label
var model_chip: UIChip
var settings_btn: UIButton
var price_lbl: Label
var select_all_btn: UIButton
var invert_btn: UIButton
var art_btn: UIButton
var generate_btn: UIButton
var trial_btn: UIButton
var modal_layer: CanvasLayer
var project_status_lbl: Label
var gap_lbl: Label
var fill_visuals_btn: UIButton
var rows_box: VBoxContainer
var _load_view: LoadingView
var _content: VBoxContainer
var _rows: Array = []
var _picked: Dictionary = {}
var _checks: Dictionary = {}
var _price_note: String = ""
var _total_chars: int = 0
var _brief_chars: int = 0
var _total_quotes: int = 0
var _unit_price: float = 2.0
var _model_info: Dictionary = {}
var _busy: bool = false
var offline_text := true:
	set(value):
		offline_text = value
		_update_header_summary()
var _project_id: String = ""
var _selectable: Dictionary = {}
var _gap_subpage: String = "portrait"


func _init() -> void:
	size_flags_vertical = Control.SIZE_EXPAND_FILL
	add_to_group(UITheme.GROUP)
	_load_view = LoadingView.new("book-open", LoadingView.Layout.CHAPTERS)
	add_child(_load_view)
	_content = VBoxContainer.new()
	_content.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_content.add_theme_constant_override("separation", UITheme.space(3))
	add_child(_content)
	_build()


func _build() -> void:
	var head: UIPanel = UIPanel.new("card", {"pad_h": float(UITheme.space(4)), "pad_v": float(UITheme.space(3))})
	_content.add_child(head)
	var head_v: VBoxContainer = VBoxContainer.new()
	head_v.add_theme_constant_override("separation", UITheme.space(2))
	head.add_child(head_v)

	var top_row := HFlowContainer.new()
	top_row.add_theme_constant_override("h_separation", UITheme.space(3))
	top_row.add_theme_constant_override("v_separation", UITheme.space(2))
	head_v.add_child(top_row)
	summary_lbl = UITheme.label("已选 0 章", "text_primary", "font_size_base", true, "title")
	top_row.add_child(summary_lbl)
	scale_lbl = UITheme.label("", "text_muted", "font_size_hud")
	scale_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	top_row.add_child(scale_lbl)
	model_chip = UIChip.new("模型：检查中…", "neutral", "cpu")
	top_row.add_child(model_chip)
	settings_btn = UIButton.new("模型设置", "ghost", "settings")
	settings_btn.font_key = "font_size_hud"
	settings_btn.pressed.connect(func() -> void: open_settings_requested.emit())
	top_row.add_child(settings_btn)

	var row := HFlowContainer.new()
	row.add_theme_constant_override("h_separation", UITheme.space(3))
	row.add_theme_constant_override("v_separation", UITheme.space(2))
	head_v.add_child(row)
	price_lbl = UITheme.label("", "text_muted", "font_size_hud")
	price_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	row.add_child(price_lbl)
	select_all_btn = UIButton.new("全选未纳入", "ghost", "list-checks")
	select_all_btn.pressed.connect(_select_unprocessed)
	row.add_child(select_all_btn)
	invert_btn = UIButton.new("反选", "ghost")
	invert_btn.tooltip_text = "反转所有可勾选章节的选择"
	invert_btn.pressed.connect(_invert_selection)
	row.add_child(invert_btn)
	trial_btn = UIButton.new("快速试玩", "secondary", "zap")
	trial_btn.tooltip_text = "只演所选首章开篇约 3000 字。临时试玩，保留勾选，完整生成时重新制作。"
	trial_btn.pressed.connect(func() -> void: trial_requested.emit(_picked_indices()))
	row.add_child(trial_btn)
	generate_btn = UIButton.new("完整生成", "primary", "wand-2")
	generate_btn.tooltip_text = "生成可试玩的剧情，完成后自动加入作品。"
	generate_btn.pressed.connect(func() -> void: _request_generation(_picked_indices(), generate_btn))
	row.add_child(generate_btn)

	var status_row := HFlowContainer.new()
	head_v.add_child(status_row)
	project_status_lbl = UITheme.label("", "text_muted", "font_size_hud")
	project_status_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	project_status_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	status_row.add_child(project_status_lbl)
	gap_lbl = UITheme.label("", "text_primary", "font_size_hud")
	gap_lbl.mouse_filter = Control.MOUSE_FILTER_PASS
	status_row.add_child(gap_lbl)
	fill_visuals_btn = UIButton.new("补素材", "secondary", "image")
	fill_visuals_btn.pressed.connect(func() -> void: fill_visuals_requested.emit(_gap_subpage))
	status_row.add_child(fill_visuals_btn)
	art_btn = UIButton.new("所选章节美术", "secondary", "image")
	status_row.add_child(art_btn)
	status_row.hide()

	var scroll: ScrollContainer = ScrollContainer.new()
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.custom_minimum_size.y = UITheme.px(96)
	scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_RESERVE
	scroll.follow_focus = true
	_content.add_child(scroll)
	rows_box = VBoxContainer.new()
	rows_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	rows_box.add_theme_constant_override("separation", UITheme.space(1))
	scroll.add_child(rows_box)


func set_load_message(message: String, loading: bool = false) -> void:
	_load_view.set_message(message, loading)
	_content.visible = message.is_empty()


func set_busy(busy: bool) -> void:
	_busy = busy
	select_all_btn.disabled = busy or not _rows.any(_is_unprocessed)
	invert_btn.disabled = busy or _selectable.is_empty()
	for chk in _checks.values():
		chk.disabled = busy
	var ids := selected_art_chapters()
	art_btn.disabled = busy or ids.is_empty()
	art_btn.tooltip_text = "请只勾选已生成并加入作品的章节" if ids.is_empty() else "查看这 %d 章所需的图片和费用，不重做剧本" % ids.size()
	generate_btn.disabled = busy or _picked_indices().is_empty()
	trial_btn.disabled = generate_btn.disabled


func set_chapters(resp: Dictionary) -> void:
	var project_id: String = str(resp.get("project_id", ""))
	var first_load: bool = project_id != _project_id
	if first_load:
		_project_id = project_id
		_picked.clear()
	var raw: Variant = resp.get("chapters", [])
	_rows = (raw as Array) if typeof(raw) == TYPE_ARRAY else []
	_price_note = str(resp.get("price_note", ""))
	_total_chars = int(resp.get("total_chars", 0))
	_brief_chars = int(resp.get("brief_chars", 0))
	_total_quotes = int(resp.get("total_quotes", 0))
	_unit_price = float(resp.get("unit_price", 2.0))
	_model_info = resp.get("model_info", {}) if typeof(resp.get("model_info")) == TYPE_DICTIONARY else {}
	var project_count: int = int(resp.get("project_chapter_count", 0))
	var skipped: PackedStringArray = []
	for span in resp.get("skipped_ranges", []):
		var first: int = int(span.get("first", 0))
		var last: int = int(span.get("last", first))
		skipped.append(str(first) if first == last else "%d–%d" % [first, last])
	project_status_lbl.text = "作品已纳入 %d 章" % project_count
	if not skipped.is_empty():
		project_status_lbl.text += " · 播放跳过第 %s 章" % "、".join(skipped)
	var needs: Dictionary = resp.get("visual_gaps", {})
	var counts: String = describe_visual_gaps(needs)
	gap_lbl.text = "待补 " + counts if counts != "" else ("立绘与背景已齐" if not needs.is_empty() else "")
	gap_lbl.tooltip_text = _describe_gap_items(needs)
	_gap_subpage = "background" if needs.get("masters", []).is_empty() and needs.get("expressions", []).is_empty() else "portrait"
	fill_visuals_btn.visible = counts != ""
	(project_status_lbl.get_parent() as Control).visible = project_count > 0
	_selectable.clear()
	for r in _rows:
		if r is Dictionary and _is_selectable(r):
			_selectable[int(r.get("index", -1))] = r
	for k in _picked.keys():
		if not _selectable.has(k):
			_picked.erase(k)
	if first_load and not _rows.is_empty():
		var first: Dictionary = _rows[0] if typeof(_rows[0]) == TYPE_DICTIONARY else {}
		if str(first.get("state", "none")) == "none" and _selectable.has(int(first.get("index", 0))):
			_picked[int(first.get("index", 0))] = true
	_rebuild()


func clear_selection() -> void:
	_picked.clear()
	_sync_selection()


func _picked_indices() -> Array:
	var out: Array = []
	for k in _picked.keys():
		if bool(_picked[k]):
			out.append(int(k))
	out.sort()
	return out


func selected_art_chapters() -> Array:
	var ids := []
	for idx in _picked_indices():
		var row: Dictionary = _selectable[idx]
		if not row.get("in_project", false) or not row.get("id"):
			return []
		ids.append(row.id)
	return ids


func _selected_stats() -> Dictionary:
	var chars: int = 0
	var quotes: int = 0
	for idx in _picked_indices():
		var row: Dictionary = _selectable[idx]
		chars += int(row.get("char_count", 0))
		quotes += int(row.get("quote_count", 0))
	return {"chars": chars, "quotes": quotes, "estimate": chars * _unit_price / 1000000.0}


func _request_generation(indices: Array, trigger: UIButton) -> void:
	if _busy or indices.is_empty():
		return
	var existing: PackedStringArray = []
	var fresh: Array = []
	for idx in indices:
		var row: Dictionary = _selectable[idx]
		if row.get("in_project", false) or row.get("state") in ["done", "warn"] or row.has("pack_dir"):
			existing.append(str(row.get("title", "第 %d 章" % (idx + 1))))
		else:
			fresh.append(idx)
	if existing.is_empty():
		generate_requested.emit(indices, false)
		return

	var project := _project_id
	var summary := "已生成 %d 章" % existing.size()
	if not fresh.is_empty():
		summary += "  ·  未生成 %d 章" % fresh.size()
	var dialog := UIModal.new("重新生成已有章节？", summary, "refresh-cw", Vector2(540, 254), true)
	var panel := UIPanel.new("inset", {"pad_h": UITheme.space(3), "pad_v": UITheme.space(2)})
	var titles := "、".join(existing.slice(0, 3))
	if existing.size() > 3:
		titles += " 等 %d 章" % existing.size()
	var label := UITheme.label(titles, "text_primary", "font_size_base", true)
	label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	label.max_lines_visible = 2
	label.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	label.tooltip_text = "\n".join(existing)
	label.mouse_filter = Control.MOUSE_FILTER_PASS
	panel.add_child(label)
	dialog.body.add_child(panel)
	var notice := UITheme.label("新剧情会替换以上章节的生成结果，小说原文不变。\n使用在线模型可能再次计费。", "text_muted", "font_size_hud")
	notice.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	dialog.body.add_child(notice)
	var cancel := dialog.add_footer_button("取消", "ghost")
	cancel.pressed.connect(dialog.close)
	var submit := func(chosen: Array, force: bool) -> void:
		for button in dialog.footer.get_children():
			button.disabled = true
		dialog.close()
		if project == _project_id and is_visible_in_tree() and not _busy:
			generate_requested.emit(chosen, force)
	if not fresh.is_empty():
		var only_new := dialog.add_footer_button("仅生成新章")
		only_new.pressed.connect(submit.bind(fresh, false))
	var redo := dialog.add_footer_button("重新生成" if fresh.is_empty() else "生成所选 %d 章" % indices.size(), "primary", "refresh-cw")
	redo.pressed.connect(submit.bind(indices, true))
	focus_behavior_recursive = Control.FOCUS_BEHAVIOR_DISABLED
	dialog.closed.connect(func() -> void: focus_behavior_recursive = Control.FOCUS_BEHAVIOR_INHERITED)
	dialog.restore_focus_on_close(trigger)
	dialog.closed.connect(dialog.queue_free)
	modal_layer.add_child(dialog)
	dialog.open()
	cancel.grab_focus()


func _update_header_summary() -> void:
	var picked: Array = _picked_indices()
	var st: Dictionary = _selected_stats()
	summary_lbl.text = "已选 %d / %d 章（%d 字 · %d 句对白）" % [
		picked.size(), _rows.size(), int(st["chars"]), int(st["quotes"])
	]
	scale_lbl.text = "全书共 %d 字 · %d 句对白" % [_total_chars, _total_quotes]
	var full_book := not picked.is_empty() and picked.size() == _rows.size()
	if _brief_chars > 0 and full_book and not offline_text:
		scale_lbl.text += " · 全书生成包含简介提炼，短篇可能发送全文"
	if not _model_info.is_empty():
		var m_name: String = str(_model_info.get("model", "未配置"))
		var demo: bool = bool(_model_info.get("demo_mode", false))
		var key_ok: bool = bool(_model_info.get("api_key_configured", false))
		var allow_rem: bool = bool(_model_info.get("allow_remote", false))
		var loc: String = str(_model_info.get("locality", "remote"))
		if demo:
			model_chip.text = "模式：无模型演示（本地规则）"
			model_chip.tone = "info"
		elif loc == "local" or (allow_rem and not str(_model_info.get("base_url", "")).is_empty()):
			model_chip.text = "当前模型：%s" % m_name
			model_chip.tone = "success"
		elif key_ok and not allow_rem:
			model_chip.text = "模型：%s（待授权远程）" % m_name
			model_chip.tone = "warning"
		else:
			model_chip.text = "模型：%s（未配密钥，将用本地规则）" % m_name
			model_chip.tone = "warning"
	if offline_text:
		price_lbl.text = "剧本离线生成 · 不调用模型 · 文本费用 ¥0"
		return
	var est_val: float = float(st["estimate"])
	if full_book:
		est_val += _brief_chars * _unit_price / 1000000.0
	price_lbl.text = "所选剧本按字数粗估 ¥%.4f（单价 ¥%.2f/百万字 · %s）" % [
		est_val, _unit_price, _price_note if _price_note != "" else "估算"
	]


func _select_unprocessed() -> void:
	for r in _rows:
		if _is_unprocessed(r):
			_picked[int(r.get("index", 0))] = true
	_sync_selection()


func _invert_selection() -> void:
	var inverted: Dictionary = {}
	for index in _selectable:
		if not bool(_picked.get(index, false)):
			inverted[index] = true
	_picked = inverted
	_sync_selection()


func _sync_selection() -> void:
	for index in _checks:
		_checks[index].set_toggled_silently(bool(_picked.get(index, false)))
	_update_header_summary()
	set_busy(_busy)
	estimate_requested.emit(_picked_indices())


func set_estimate(est: Dictionary) -> void:
	if offline_text:
		return
	var e: Variant = est.get("estimate", {})
	if typeof(e) != TYPE_DICTIONARY:
		return
	var chars: int = int(est.get("char_count", _selected_stats()["chars"]))
	var quotes: int = int(est.get("quote_count", _selected_stats()["quotes"]))
	price_lbl.text = "所选剧本 %d 字（%d 句对白） · 按字数粗估 ¥%.4f（单价 ¥%.2f/百万字，%s）" % [
		chars, quotes, float((e as Dictionary).get("amount", 0.0)), _unit_price, str((e as Dictionary).get("note", "估算"))
	]


func _rebuild() -> void:
	for child in rows_box.get_children():
		rows_box.remove_child(child)
		child.queue_free()
	_checks.clear()
	for r in _rows:
		if typeof(r) == TYPE_DICTIONARY:
			rows_box.add_child(_make_row(r))
	_align_rows()
	_update_header_summary()
	set_busy(_busy)


func _align_rows() -> void:
	var content_height: float = UITheme.px(38)
	# The title fills the remaining space. The four columns after it share their widths.
	var widths: PackedFloat32Array = [0.0, 0.0, 0.0, 0.0]
	var rows: Array[HBoxContainer] = []
	for panel in rows_box.get_children():
		var row: HBoxContainer = panel.get_child(0)
		rows.append(row)
		content_height = maxf(content_height, row.get_combined_minimum_size().y)
		for i in range(widths.size()):
			var column: Control = row.get_child(i + 2)
			widths[i] = maxf(widths[i], column.get_combined_minimum_size().x)
	for row in rows:
		row.custom_minimum_size.y = content_height
		for i in range(widths.size()):
			var column: Control = row.get_child(i + 2)
			column.custom_minimum_size.x = widths[i]


static func _is_selectable(r: Dictionary) -> bool:
	return str(r.get("state", "none")) in ["none", "failed", "done", "warn"]


static func _is_unprocessed(row: Variant) -> bool:
	return row is Dictionary and _is_selectable(row) and not bool(row.get("in_project", false))


static func describe_visual_gaps(gaps: Dictionary) -> String:
	var labels: PackedStringArray = []
	for pair in [["masters", "张定妆照"], ["expressions", "个表情差分"], ["backgrounds", "处场景背景"]]:
		var count: int = gaps.get(pair[0], []).size()
		if count > 0:
			labels.append("%d %s" % [count, pair[1]])
	return " · ".join(labels)


static func _describe_gap_items(gaps: Dictionary) -> String:
	var lines: PackedStringArray = []
	for row in gaps.get("masters", []):
		var variant: Variant = row.get("variant")
		lines.append("定妆照 · %s · %s" % [row.get("character_name", ""), "默认造型" if variant == null or variant == "default" else variant])
	for row in gaps.get("expressions", []):
		lines.append("表情差分 · %s · %s" % [row.get("character_name", ""), row.get("expression", "")])
	for row in gaps.get("backgrounds", []):
		lines.append("场景背景 · %s" % row.get("name", row.get("location", "")))
	var visible_lines: PackedStringArray = lines.slice(0, 12)
	if lines.size() > visible_lines.size():
		visible_lines.append("其余 %d 项见素材页" % (lines.size() - visible_lines.size()))
	return "\n".join(visible_lines)


func _make_row(r: Dictionary) -> Control:
	var idx: int = int(r.get("index", 0))
	var state: String = str(r.get("state", "none"))
	var panel: UIPanel = UIPanel.new("inset", {"pad_h": float(UITheme.space(3)), "pad_v": float(UITheme.space(1.5))})
	var row: HBoxContainer = HBoxContainer.new()
	row.add_theme_constant_override("separation", UITheme.space(3))
	panel.add_child(row)
	var selectable: bool = _is_selectable(r)
	var chk: UIToggle = UIToggle.new(bool(_picked.get(idx, false)))
	chk.disabled = not selectable or _busy
	chk.visible = selectable
	if selectable:
		_checks[idx] = chk
	chk.toggled.connect(func(on: bool) -> void:
		if on:
			_picked[idx] = true
		else:
			_picked.erase(idx)
		_update_header_summary()
		set_busy(_busy)
		estimate_requested.emit(_picked_indices())
	)
	var slot := CenterContainer.new()
	slot.custom_minimum_size = Vector2(UITheme.px(48), 0)
	slot.add_child(chk)
	row.add_child(slot)
	var title: Label = UITheme.label(str(r.get("title", "")), "text_primary", "font_size_base")
	title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	title.clip_text = true
	title.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	title.tooltip_text = title.text
	row.add_child(title)
	var stat_txt: String = "%d 字 · %d 句对白" % [int(r.get("char_count", 0)), int(r.get("quote_count", 0))]
	var stat_lbl: Label = UITheme.label(stat_txt, "text_muted", "font_size_hud")
	stat_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	row.add_child(stat_lbl)
	var meta: Array = STATE_TEXT.get(state, [state, "neutral"])
	if bool(r.get("in_project", false)) and state in ["done", "warn"]:
		meta = ["已纳入作品" if state == "done" else "已纳入 · 待确认", meta[1]]
	var status_column := HBoxContainer.new()
	var badge := UIChip.new(str(meta[0]), str(meta[1]))
	badge.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	status_column.add_child(badge)
	row.add_child(status_column)
	var cost_txt: String = ""
	if r.get("cost_incomplete", false):
		cost_txt = "待核账"
	elif float(r.get("cost", 0.0)) > 0.0:
		cost_txt = "≈¥%.6f" % float(r.get("cost", 0.0))
	elif state == "none":
		cost_txt = "≈¥%.4f" % float(r.get("estimate", 0.0))
	var cost: Label = UITheme.label(cost_txt, "text_muted", "font_size_hud")
	if r.get("cost_incomplete", false):
		cost.tooltip_text = "有请求缺少完整价格或用量，请核对服务商账单。"
	elif state != "none" and cost_txt:
		cost.tooltip_text = "按已返回的用量估算。多章任务均分费用，实际金额以服务商账单为准。"
	cost.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	row.add_child(cost)
	var action_column := CenterContainer.new()
	row.add_child(action_column)
	if state == "done" or state == "warn":
		var play: UIButton = UIButton.new("试玩", "ghost", "play")
		play.font_key = "font_size_hud"
		play.disabled = _busy
		var pack_dir: String = str(r.get("pack_dir", ""))
		var scene_id: String = str(r.get("scene_id", ""))
		var notices: PackedStringArray = []
		var preview_end: int = int(r.get("preview_end_chapter", 0))
		if preview_end > 0:
			notices.append("从第 %d 章玩到第 %d 章" % [idx + 1, preview_end] if preview_end > idx + 1 else "试玩第 %d 章" % [idx + 1])
		var preview_notice: String = str(r.get("preview_notice", ""))
		if preview_notice != "":
			notices.append(preview_notice)
		var review_count: int = int(r.get("preview_review_count", 0))
		if review_count > 0:
			notices.append("本章试玩有 %d 处人物标注或分场待核对。" % review_count)
		play.tooltip_text = "\n".join(notices)
		play.pressed.connect(func() -> void: play_requested.emit(pack_dir, scene_id))
		action_column.add_child(play)
	elif state == "failed":
		var retry: UIButton = UIButton.new("重试", "ghost", "refresh-cw")
		retry.font_key = "font_size_hud"
		retry.disabled = _busy
		retry.tooltip_text = str(r.get("last_error", ""))
		retry.pressed.connect(func() -> void: _request_generation([idx], retry))
		action_column.add_child(retry)
		if str(r.get("last_error", "")) != "":
			panel.tooltip_text = str(r.get("last_error", ""))
	return panel


func refresh_theme() -> void:
	_rebuild.call_deferred()
