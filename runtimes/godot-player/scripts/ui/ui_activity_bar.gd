class_name UIActivityBar
extends PanelContainer
## Studio 底部活动栏：当前任务名称、步骤进度、实时计时、成本、可展开的实时日志。
##
## 状态：idle / running / success / error。`set_progress`、`sync_logs` 与 `log_line` 可在任务中反复调用。

signal job_control_requested(action: String)
signal play_requested
signal review_requested

var _generation: HBoxContainer
var _usage: Label
var _pause: UIButton
var _cancel: UIButton
var _play: UIButton
var _review: UIButton
var _show_reviews := true
var _summary: Dictionary = {}
var _paused: bool = false

var state: String = "idle"
var _head: HBoxContainer
var _icon: UIIcon
var _title: Label
var _task_title: String
var _detail: Label
var _pct_lbl: Label
var _progress_row: HBoxContainer
var _bar: UIProgress
var _badges: VBoxContainer
var _elapsed_chip: UIChip
var _cost_chip: UIChip
var _toggle_btn: UIButton
var _log_scroll: ScrollContainer
var _log_box: VBoxContainer
var _expanded: bool = false
var _log_count: int = 0
var _seen_logs: Dictionary = {}


func _init() -> void:
	add_to_group(UITheme.GROUP)
	var root: VBoxContainer = VBoxContainer.new()
	root.add_theme_constant_override("separation", UITheme.space(2))
	add_child(root)

	_head = HBoxContainer.new()
	_head.add_theme_constant_override("separation", UITheme.space(2))
	root.add_child(_head)

	_icon = UIIcon.new("check-circle", "muted", 20)
	# 容器重新布局时会重置直接子节点的旋转。
	var icon_slot := Control.new()
	icon_slot.mouse_filter = Control.MOUSE_FILTER_IGNORE
	icon_slot.custom_minimum_size = _icon.custom_minimum_size
	icon_slot.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	_head.add_child(icon_slot)
	icon_slot.add_child(_icon)
	_icon.pivot_offset = _icon.custom_minimum_size * 0.5

	var col: VBoxContainer = VBoxContainer.new()
	col.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	col.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	col.add_theme_constant_override("separation", 2)
	_head.add_child(col)
	_title = Label.new()
	_title.text = "空闲就绪"
	_title.clip_text = true
	_title.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	col.add_child(_title)
	_detail = Label.new()
	_detail.visible = false
	_detail.clip_text = true
	_detail.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	col.add_child(_detail)

	_pct_lbl = UITheme.label("", "accent", "font_size_hud", true)
	_pct_lbl.visible = false
	_head.add_child(_pct_lbl)

	_progress_row = HBoxContainer.new()
	resized.connect(_fit_progress)
	_progress_row.add_theme_constant_override("separation", UITheme.space(2))
	_head.add_child(_progress_row)
	_bar = UIProgress.new()
	_bar.custom_minimum_size.y = UITheme.px(10)
	_bar.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	_progress_row.add_child(_bar)

	_badges = VBoxContainer.new()
	_badges.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	_badges.add_theme_constant_override("separation", 2)
	_head.add_child(_badges)
	_elapsed_chip = UIChip.new("0.0s", "info", "clock")
	_cost_chip = UIChip.new("", "warning", "wallet")
	for chip: UIChip in [_elapsed_chip, _cost_chip]:
		chip.hide()
		chip.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
		_badges.add_child(chip)

	_toggle_btn = UIButton.new("展开日志 (0)", "ghost", "chevron-up")
	_toggle_btn.font_key = "font_size_hud"
	_toggle_btn.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	_toggle_btn.pressed.connect(toggle_log)
	_head.add_child(_toggle_btn)

	_generation = HBoxContainer.new()
	_generation.visible = false
	_generation.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	_generation.add_theme_constant_override("separation", UITheme.space(2))
	root.add_child(_generation)
	_usage = UITheme.label("", "text_muted", "font_size_hud")
	_usage.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_usage.clip_text = true
	_usage.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_generation.add_child(_usage)
	_pause = UIButton.new("暂停")
	_pause.tooltip_text = "已发出的请求会继续处理，在下一次请求或阶段开始前暂停。"
	_pause.pressed.connect(func() -> void: job_control_requested.emit("resume" if _paused else "pause"))
	_cancel = UIButton.new("取消生成", "ghost")
	_cancel.tooltip_text = "已保存的请求结果可在下次生成时复用。"
	_cancel.pressed.connect(func() -> void: job_control_requested.emit("cancel"))
	_play = UIButton.new("直接播放", "primary")
	_play.pressed.connect(func() -> void: play_requested.emit())
	_review = UIButton.new("查看待确认项")
	_review.pressed.connect(func() -> void: review_requested.emit())
	for button: UIButton in [_pause, _cancel, _play, _review]:
		button.font_key = "font_size_hud"
		_generation.add_child(button)

	_log_scroll = ScrollContainer.new()
	_log_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	_log_scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_RESERVE
	_log_scroll.visible = false
	root.add_child(_log_scroll)
	_log_box = VBoxContainer.new()
	_log_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_log_box.add_theme_constant_override("separation", 3)
	_log_scroll.add_child(_log_box)
	visibility_changed.connect(_sync_motion)
	refresh_theme()


func _fit_progress() -> void:
	_progress_row.custom_minimum_size.x = minf(UITheme.px(300), floorf(size.x * 0.28))


func _sync_motion() -> void:
	var active := state == "running" and not _paused and is_visible_in_tree() and not UITheme.reduce_motion
	set_process(active)
	if not active:
		_icon.rotation = 0.0
	_bar.set_activity_motion(active)


func _process(delta: float) -> void:
	_icon.rotation = fposmod(_icon.rotation + TAU * delta / 1.6, TAU)


func clear_generation() -> void:
	_summary = {}
	_paused = false
	_sync_motion()
	_generation.hide()
	if _generation.get_parent() == _progress_row:
		_generation.reparent(_head.get_parent(), false)
		_head.get_parent().move_child(_generation, 1)
		_usage.show()


func update_generation(job: Dictionary, pending: bool = false) -> void:
	_summary = {}
	_generation.show()
	_play.hide()
	_review.hide()
	_pause.show()
	_cancel.show()
	var cancelling: bool = bool(job.get("cancel_requested", false))
	_paused = bool(job.get("paused", false))
	_sync_motion()
	_pause.text = "继续" if _paused else "暂停"
	_pause.disabled = cancelling or pending
	_cancel.disabled = cancelling or pending
	var g: Dictionary = job.get("generation", {})
	var applying_assets: bool = job.get("kind") == "rebuild_assets"
	_cancel.text = "取消" if applying_assets else "取消生成"
	var step: String = _task_title if applying_assets else "准备生成"
	if g.has("step"):
		step = "%d/%d  %s" % [g.step, g.step_count, g.step_label]
	if g.has("stage_detail"):
		_set_summary_line(_detail, g.stage_detail)
		_detail.show()
	if not applying_assets:
		_pct_lbl.text = "总进度 %.1f%%" % (_bar.value * 100.0)
	if cancelling:
		step = "正在取消 · 等待当前操作结束"
	elif _paused:
		step = "已暂停后续请求 · " + step
	_set_summary_line(_title, step)
	if applying_assets:
		# 素材任务没有用量信息，操作按钮直接放在进度条旁。
		if _generation.get_parent() != _progress_row:
			_usage.hide()
			_generation.reparent(_progress_row, false)
		_set_summary_line(_usage, "")
		return
	var lines: PackedStringArray = []
	if g.has("chapters"):
		lines.append("章节 %d/%d" % [g.get("completed_chapters", 0), g.chapters])
	lines.append("请求 %d 次" % g.get("requests", 0))
	lines.append("输入 %d  输出 %d  推理 %d" % [g.get("prompt_tokens", 0), g.get("completion_tokens", 0), g.get("reasoning_tokens", 0)])
	if int(g.get("requests", 0)) > 0:
		lines.append(_text_cost(g))
	if int(g.get("unsupported_controls", 0)) > 0:
		lines.insert(0, "网关未执行部分限制，请留意用量")
	_set_summary_line(_usage, "   ·   ".join(lines))


func set_reviews_visible(enabled: bool) -> void:
	_show_reviews = enabled
	if not _summary.is_empty():
		show_summary(_summary, _play.visible)


static func _text_cost(g: Dictionary) -> String:
	if int(g.get("unmetered_requests", 0)) > 0:
		return "费用未知（用量不全）"
	if g.get("estimated_cost_cny") == null:
		return "费用未知"
	return "估算 ¥%.6f" % float(g.estimated_cost_cny)


static func text_receipt(g: Dictionary) -> String:
	var cached := int(g.get("cache_hits", 0))
	var requests := int(g.get("requests", 0))
	if requests == 0:
		return "复用 %d 次 · 无新增请求" % cached if cached else ""
	var info := "%s · 输入 %d / 输出 %d token" % [_text_cost(g), g.get("prompt_tokens", 0), g.get("completion_tokens", 0)]
	if cached:
		info += " · 复用 %d 次" % cached
	if int(g.get("failed_requests", 0)):
		info += " · %d 次失败请核账" % g.failed_requests
	return info


func show_summary(g: Dictionary, playable: bool) -> void:
	_summary = g
	_generation.show()
	_pause.hide()
	_cancel.hide()
	_play.visible = playable
	_review.visible = _show_reviews
	var info: String = "%d 章  ·  %d 句对白" % [g.get("chapters", 0), g.get("dialogues", 0)]
	if _show_reviews:
		info += "  ·  %d 句说话人待确认  ·  %d 处称谓待确认" % [g.get("pending_speakers", 0), g.get("pending_merges", 0)]
	if int(g.get("unsupported_controls", 0)) > 0:
		info += "  ·  网关未执行部分限制"
	var receipt := text_receipt(g)
	if not receipt.is_empty():
		info = receipt + "  ·  " + info
	_set_summary_line(_usage, info)


func toggle_log() -> void:
	_expanded = not _expanded
	_log_scroll.visible = _expanded
	_update_toggle_text()


func _update_toggle_text() -> void:
	if _toggle_btn == null:
		return
	_toggle_btn.text = ("收起日志 (%d)" if _expanded else "展开日志 (%d)") % _log_count
	_toggle_btn.icon_name = "chevron-down" if _expanded else "chevron-up"


func set_idle(message: String = "空闲就绪") -> void:
	_apply("idle", message, "", 0.0, true)


func start(title: String) -> void:
	_log_count = 0
	_seen_logs.clear()
	for ch in _log_box.get_children():
		ch.queue_free()
	_apply("running", title, "正在准备执行环境…", 0.02, true)
	_elapsed_chip.text = "0.0s"
	_elapsed_chip.visible = true
	log_line("▶ " + title)


func set_progress(title: String, detail: String, fraction: float, cost_cny: float = 0.0, elapsed_s: float = -1.0) -> void:
	_apply("running", title, detail, fraction, false)
	if elapsed_s >= 0.0:
		_elapsed_chip.text = "%.1fs" % elapsed_s
		_elapsed_chip.visible = true
	if cost_cny > 0.0001:
		_cost_chip.text = "¥%.4f" % cost_cny
		_cost_chip.visible = true


func sync_logs(lines: Array) -> void:
	for raw in lines:
		var s: String = str(raw)
		if s != "" and not _seen_logs.has(s):
			_seen_logs[s] = true
			log_line(s)


func finish(message: String, ok: bool = true) -> void:
	_apply("success" if ok else "error", message, "", 1.0 if ok else _bar.value, false)
	log_line(("★ 完成：" if ok else "✖ 失败：") + message)


func log_line(text: String) -> void:
	_log_count += 1
	if _log_box.get_child_count() > 200:
		var first: Node = _log_box.get_child(0)
		first.queue_free()
	var tone: String = "text_muted"
	if "✖" in text or "失败" in text:
		tone = "danger"
	elif "⚠" in text:
		tone = "warning"
	elif "✓" in text or "★" in text:
		tone = "success"
	elif "▶" in text:
		tone = "text_primary"
	var lbl: Label = UITheme.label(text, tone, "font_size_hud")
	lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_log_box.add_child(lbl)
	_set_summary_line(_detail, text)
	_detail.visible = state == "running"
	_update_toggle_text()
	if is_inside_tree():
		await get_tree().process_frame
		if is_instance_valid(_log_scroll):
			var vbar: VScrollBar = _log_scroll.get_v_scroll_bar()
			if vbar != null:
				_log_scroll.scroll_vertical = int(vbar.max_value)


func _apply(new_state: String, title: String, detail: String, fraction: float, reset_badges: bool) -> void:
	if reset_badges or new_state != "running":
		clear_generation()
	state = new_state
	_task_title = title
	_set_summary_line(_title, title)
	if detail != "":
		_set_summary_line(_detail, detail)
	_detail.visible = _detail.text != "" and new_state == "running"
	_bar.indeterminate = (new_state == "running" and fraction <= 0.001)
	_bar.value = clampf(fraction, 0.0, 1.0)
	_pct_lbl.visible = new_state == "running" and fraction > 0.001
	_pct_lbl.text = "%.0f%%" % (clampf(fraction, 0.0, 1.0) * 100.0)
	if reset_badges:
		_cost_chip.visible = false
		_elapsed_chip.visible = false
	_update_toggle_text()
	refresh_theme()


func _set_summary_line(label: Label, text: String) -> void:
	label.text = text.get_slice("\n", 0).strip_edges()
	label.tooltip_text = text


func refresh_theme() -> void:
	if _icon == null:
		return
	var tone: String = "text_muted"
	var icon_name: String = "check-circle"
	var extra: Dictionary = {}
	match state:
		"running":
			tone = "accent"
			icon_name = "refresh-cw"
			extra = {"border": UITheme.col("accent", 0.7)}
		"success":
			tone = "success"
			icon_name = "check-circle"
			extra = {"border": UITheme.col("success", 0.6)}
		"error":
			tone = "danger"
			icon_name = "alert-circle"
			extra = {"border": UITheme.col("danger", 0.7)}
	extra["pad_h"] = float(UITheme.space(5))
	extra["pad_v"] = float(UITheme.space(2.5))
	add_theme_stylebox_override("panel", UITheme.style_with("panel.elevated", extra))
	_icon.icon_name = icon_name
	_icon.tone = tone
	_sync_motion()
	_title.add_theme_font_override("font", UITheme.font("body", true))
	_title.add_theme_font_size_override("font_size", UITheme.fsize())
	_title.add_theme_color_override("font_color", UITheme.col("text_primary"))
	_detail.add_theme_font_override("font", UITheme.font("body"))
	_detail.add_theme_font_size_override("font_size", UITheme.fsize("font_size_hud"))
	_detail.add_theme_color_override("font_color", UITheme.col("text_muted"))
	# 给计时、费用和日志计数留足位数，避免数字更新时挤动进度条。
	var hud_size := UITheme.fsize("font_size_hud")
	_badges.custom_minimum_size.x = UITheme.px(40) + 5 * hud_size
	_toggle_btn.custom_minimum_size.x = UITheme.px(64) + 8 * hud_size
	_fit_progress()
	var title_height: float = _title.get_combined_minimum_size().y
	var detail_height: float = _detail.get_combined_minimum_size().y
	var badges_height := _elapsed_chip.get_combined_minimum_size().y + _cost_chip.get_combined_minimum_size().y
	_head.custom_minimum_size.y = maxf(title_height + detail_height, badges_height) + 2.0
	_log_scroll.custom_minimum_size.y = UITheme.px(140)
	_bar.tone = tone if state != "idle" else "accent"
	_bar.queue_redraw()
