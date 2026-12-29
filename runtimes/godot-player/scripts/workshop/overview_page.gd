extends VBoxContainer
## 工坊概览：下一步、工作进度入口、待确认事项和发布检查。
## 只展示后端给出的 next_step / inbox 条目；条目类型与动作均为开放字符串，
## 未知类型按通用条目渲染，动作只回传 id，语义由服务端解释。

signal next_step_requested(page: String)
signal progress_link_requested(page: String, subpage: String)
signal inbox_action_requested(item_id: String, action: String, item: Dictionary)
signal story_brief_saved(brief: String)
signal story_brief_requested

const LoadingView = preload("res://scripts/ui/ui_workshop_loading.gd")
const LEVEL_TONE: Dictionary = {"error": "danger", "warning": "warning", "info": "info"}
const TYPE_LABEL: Dictionary = {
	"character": "角色", "scene": "场景", "speaker": "说话人", "validation": "校验",
	"asset": "素材", "license": "许可证",
}
const PROGRESS_LINKS: Array = [
	["chapters", "", "章节", "book-open"],
	["characters", "", "角色", "users"],
	["stage", "", "演出", "clapperboard"],
	["assets", "portrait", "人物立绘", "user-round"],
	["assets", "background", "场景背景", "image"],
	["assets", "music", "配乐音效", "music"],
	["assets", "fx", "舞台特效", "sparkles"],
	["assets", "voice", "角色配音", "mic"],
]

var next_title: Label
var next_detail: Label
var next_btn: UIButton
var quick_start: UIButton
var quick_trial: UIButton
var art_plan: UIButton
var quick_play: UIButton
var quick_web: UIButton
var quick_publish: UIButton
var _quick_hint: Label
var _quick_row: HFlowContainer
var inbox_box: VBoxContainer
var inbox_count_chip: UIChip
var _plan_panel: UIPanel
var plan_box: VBoxContainer
var auto_exploration: CheckBox
var publish_section: Control
var _load_view: LoadingView
var _scroll: ScrollContainer
var _brief_panel: UIPanel
var _brief_edit: TextEdit
var _brief_draft: UIButton
var _brief_save: UIButton
var _brief_status: Label
var _saved_brief: String = ""
var _busy: bool = false
var _inbox_panel: UIPanel
var _progress_grid: GridContainer
var _progress_labels: Dictionary = {}
var _progress_buttons: Dictionary = {}
var _details: BoxContainer
var _next_page: String = "overview"
var _inbox: Dictionary = {}
var _expanded: Dictionary = {}


func _init() -> void:
	size_flags_vertical = Control.SIZE_EXPAND_FILL
	add_to_group(UITheme.GROUP)
	_load_view = LoadingView.new("layout-dashboard", LoadingView.Layout.OVERVIEW)
	add_child(_load_view)
	_scroll = ScrollContainer.new()
	_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	_scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_SHOW_ALWAYS
	_scroll.follow_focus = true
	add_child(_scroll)
	_build()
	resized.connect(_layout_sections)


func _build() -> void:
	var body: VBoxContainer = VBoxContainer.new()
	body.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	body.add_theme_constant_override("separation", UITheme.space(3))
	_scroll.add_child(body)
	var next_panel: UIPanel = UIPanel.new("card", {"pad_h": float(UITheme.space(4)), "pad_v": float(UITheme.space(3))})
	body.add_child(next_panel)
	var actions := VBoxContainer.new()
	actions.add_theme_constant_override("separation", UITheme.space(3))
	next_panel.add_child(actions)
	_quick_row = HFlowContainer.new()
	_quick_row.add_theme_constant_override("h_separation", UITheme.space(3))
	actions.add_child(_quick_row)
	_quick_row.hide()
	quick_trial = UIButton.new("快速试玩", "secondary", "zap")
	quick_trial.tooltip_text = "临时试玩首章开篇约 3000 字。想从其他章节开始，请前往章节页勾选。"
	_quick_row.add_child(quick_trial)
	quick_start = UIButton.new("完整生成", "primary", "sparkles")
	_quick_row.add_child(quick_start)
	art_plan = UIButton.new("美术制作计划", "secondary", "image")
	_quick_row.add_child(art_plan)
	_quick_row.add_theme_constant_override("v_separation", UITheme.space(2))
	quick_play = UIButton.new("桌面试玩", "secondary", "monitor")
	_quick_row.add_child(quick_play)
	quick_web = UIButton.new("网页试玩", "secondary", "external-link")
	_quick_row.add_child(quick_web)
	quick_publish = UIButton.new("发布游戏", "secondary", "rocket")
	_quick_row.add_child(quick_publish)
	_quick_hint = UITheme.label("选章节和定妆照，先看费用再生成", "text_muted", "font_size_hud")
	_quick_hint.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	_quick_row.add_child(_quick_hint)
	var row: HBoxContainer = HBoxContainer.new()
	row.add_theme_constant_override("separation", UITheme.space(3))
	actions.add_child(row)
	row.add_child(UIIcon.new("compass", "accent", 24))
	var col: VBoxContainer = VBoxContainer.new()
	col.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	col.add_theme_constant_override("separation", 2)
	row.add_child(col)
	col.add_child(UITheme.label("下一步", "text_muted", "font_size_hud"))
	next_title = UITheme.label("", "text_primary", "font_size_base", true, "title")
	col.add_child(next_title)
	next_detail = UITheme.label("", "text_muted", "font_size_hud")
	next_detail.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	col.add_child(next_detail)
	next_btn = UIButton.new("继续", "primary", "chevron-right")
	next_btn.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	next_btn.pressed.connect(func() -> void: next_step_requested.emit(_next_page))
	row.add_child(next_btn)

	_brief_panel = UIPanel.new("card", {"pad_h": float(UITheme.space(4)), "pad_v": float(UITheme.space(3))})
	body.add_child(_brief_panel)
	_brief_panel.hide()
	var brief_col := VBoxContainer.new()
	brief_col.add_theme_constant_override("separation", UITheme.space(2))
	_brief_panel.add_child(brief_col)
	var brief_head := HFlowContainer.new()
	brief_head.add_theme_constant_override("h_separation", UITheme.space(2))
	brief_col.add_child(brief_head)
	var brief_title := UITheme.label("作品简介", "text_primary", "font_size_base", true, "title")
	brief_title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	brief_head.add_child(brief_title)
	_brief_status = UITheme.label("", "text_muted", "font_size_hud")
	brief_head.add_child(_brief_status)
	_brief_draft = UIButton.new("生成初稿", "secondary", "wand-2")
	_brief_draft.pressed.connect(func() -> void: story_brief_requested.emit())
	brief_head.add_child(_brief_draft)
	_brief_save = UIButton.new("保存", "secondary", "check")
	_brief_save.disabled = true
	_brief_save.pressed.connect(func() -> void: story_brief_saved.emit(_brief_edit.text.strip_edges()))
	brief_head.add_child(_brief_save)
	_brief_edit = TextEdit.new()
	_brief_edit.custom_minimum_size.y = UITheme.px(92)
	_brief_edit.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	_brief_edit.placeholder_text = "概括时代地域、题材和叙事气质。选章生成不会自动提炼全书简介。"
	_brief_edit.text_changed.connect(_update_brief_save)
	UIInputStyle.apply(_brief_edit)
	brief_col.add_child(_brief_edit)

	var progress_panel: UIPanel = UIPanel.new("card", {"pad_h": float(UITheme.space(4)), "pad_v": float(UITheme.space(3))})
	body.add_child(progress_panel)
	var progress_col: VBoxContainer = VBoxContainer.new()
	progress_col.add_theme_constant_override("separation", UITheme.space(2))
	progress_panel.add_child(progress_col)
	var progress_head: HBoxContainer = HBoxContainer.new()
	progress_col.add_child(progress_head)
	var progress_title: Label = UITheme.label("工作进展", "text_primary", "font_size_base", true, "title")
	progress_title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	progress_head.add_child(progress_title)
	var publish_link: UIButton = UIButton.new("发布与导出", "ghost", "arrow-down")
	publish_link.font_key = "font_size_hud"
	publish_link.pressed.connect(focus_section.bind("publish"))
	progress_head.add_child(publish_link)
	_progress_grid = GridContainer.new()
	_progress_grid.columns = 4
	_progress_grid.add_theme_constant_override("h_separation", UITheme.space(2))
	_progress_grid.add_theme_constant_override("v_separation", UITheme.space(2))
	progress_col.add_child(_progress_grid)
	for entry in PROGRESS_LINKS:
		_add_progress_link(entry[0], entry[1], entry[2], entry[3])

	_details = BoxContainer.new()
	_details.add_theme_constant_override("separation", UITheme.space(3))
	body.add_child(_details)
	_inbox_panel = UIPanel.new("card", {"pad_h": float(UITheme.space(4)), "pad_v": float(UITheme.space(3))})
	_inbox_panel.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_inbox_panel.size_flags_vertical = Control.SIZE_SHRINK_BEGIN
	_details.add_child(_inbox_panel)
	var inbox_col: VBoxContainer = VBoxContainer.new()
	inbox_col.add_theme_constant_override("separation", UITheme.space(2))
	_inbox_panel.add_child(inbox_col)
	var head: HBoxContainer = HBoxContainer.new()
	head.add_theme_constant_override("separation", UITheme.space(2))
	inbox_col.add_child(head)
	head.add_child(UITheme.label("待确认", "text_primary", "font_size_base", true, "title"))
	inbox_count_chip = UIChip.new("0", "neutral")
	head.add_child(inbox_count_chip)
	inbox_box = VBoxContainer.new()
	inbox_box.add_theme_constant_override("separation", UITheme.space(1))
	inbox_col.add_child(inbox_box)

	var side: VBoxContainer = VBoxContainer.new()
	side.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	side.add_theme_constant_override("separation", UITheme.space(3))
	_details.add_child(side)
	publish_section = preload("res://scripts/workshop/publish_page.gd").new()
	side.add_child(publish_section)
	_plan_panel = UIPanel.new("card", {"pad_h": float(UITheme.space(4)), "pad_v": float(UITheme.space(3))})
	side.add_child(_plan_panel)
	var plan_col := VBoxContainer.new()
	_plan_panel.add_child(plan_col)
	plan_col.add_child(UITheme.label("作品设置", "text_primary", "font_size_base", true, "title"))
	plan_box = VBoxContainer.new()
	plan_box.add_theme_constant_override("separation", UITheme.space(1))
	plan_col.add_child(plan_box)
	auto_exploration = CheckBox.new()
	auto_exploration.text = "自动编排探索"
	auto_exploration.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
	auto_exploration.tooltip_text = "生成章节时根据剧情安排地图入口和可选对话。关闭后保留已生成的探索。"
	auto_exploration.custom_minimum_size.y = UITheme.px(40)
	UIInputStyle.apply(auto_exploration)
	plan_col.add_child(auto_exploration)
	_plan_panel.hide()


func _add_progress_link(page: String, subpage: String, title: String, icon: String) -> void:
	var key: String = subpage if subpage != "" else page
	var button: UIButton = UIButton.new("", "secondary")
	button.name = key
	button.accessibility_name = title
	button.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	button.custom_minimum_size.y = UITheme.px(58)
	button.pressed.connect(func() -> void: progress_link_requested.emit(page, subpage))
	_progress_grid.add_child(button)
	var row: HBoxContainer = HBoxContainer.new()
	row.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	row.offset_left = UITheme.space(3)
	row.offset_right = -UITheme.space(3)
	row.mouse_filter = Control.MOUSE_FILTER_IGNORE
	row.add_theme_constant_override("separation", UITheme.space(2))
	button.add_child(row)
	var symbol: UIIcon = UIIcon.new(icon, "accent", UITheme.px(20))
	symbol.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	row.add_child(symbol)
	var labels: VBoxContainer = VBoxContainer.new()
	labels.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	labels.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	labels.mouse_filter = Control.MOUSE_FILTER_IGNORE
	labels.add_theme_constant_override("separation", 0)
	row.add_child(labels)
	var heading: Label = UITheme.label(title, "text_primary", "font_size_base", true)
	heading.clip_text = true
	labels.add_child(heading)
	var detail: Label = UITheme.label("", "text_muted", "font_size_hud")
	detail.clip_text = true
	detail.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	labels.add_child(detail)
	var arrow: UIIcon = UIIcon.new("chevron-right", "muted", UITheme.px(16))
	arrow.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	row.add_child(arrow)
	_progress_buttons[key] = button
	_progress_labels[key] = detail


func _layout_sections() -> void:
	_progress_grid.columns = 4 if size.x >= UITheme.px(820) else 2
	_details.vertical = size.x < UITheme.px(860)


func focus_section(section: String) -> void:
	var target: Control = publish_section if section == "publish" else _inbox_panel
	_scroll.ensure_control_visible.call_deferred(target)


func reset_scroll() -> void:
	_scroll.scroll_vertical = 0


func set_load_message(message: String, loading: bool = false) -> void:
	_load_view.set_message(message, loading)
	_scroll.visible = message.is_empty()


func set_next_step(step: Dictionary) -> void:
	_next_page = str(step.get("page", "overview"))
	next_title.text = str(step.get("title", ""))
	next_detail.text = str(step.get("detail", ""))
	next_btn.text = str(step.get("cta", "继续"))


func set_story_brief(brief: Variant, reset: bool = false) -> void:
	if reset or _brief_edit.text.strip_edges() == _saved_brief:
		_brief_edit.text = brief if brief is String else ""
	_saved_brief = brief if brief is String else ""
	if reset:
		_brief_edit.editable = true
		_brief_status.text = ""
	_brief_panel.visible = not reset
	_update_brief_save()


func set_story_brief_saving(saving: bool, message: String = "") -> void:
	_brief_edit.editable = not saving
	_update_brief_save()
	_brief_status.text = message


func show_story_brief_draft(draft: String) -> void:
	if _brief_edit.editable and _brief_edit.text.strip_edges().is_empty() and not draft.is_empty():
		_brief_edit.text = draft
		_update_brief_save()
		_brief_status.text = "初稿未保存"


func set_busy(busy: bool) -> void:
	_busy = busy
	quick_start.disabled = busy
	quick_trial.disabled = busy
	art_plan.disabled = busy
	quick_play.disabled = busy
	quick_web.disabled = busy
	quick_publish.disabled = busy
	auto_exploration.disabled = busy
	_update_brief_save()


func _update_brief_save() -> void:
	var brief: String = _brief_edit.text.strip_edges()
	_brief_draft.disabled = _busy or not _brief_edit.editable or not brief.is_empty()
	_brief_draft.tooltip_text = "向文本模型发送全书选段（可能含未选章节）和已有角色、地点，确认后再保存。" if brief.is_empty() else "清空编辑框后可生成初稿，保存前不会更改原简介。"
	_brief_save.disabled = not _brief_edit.editable or brief == _saved_brief or brief.length() > 600
	_brief_status.text = "最多 600 字" if brief.length() > 600 else ""


func set_progress_links(status: Dictionary, enabled: bool) -> void:
	_quick_row.visible = enabled
	quick_play.visible = not publish_section.play_btn.disabled
	quick_trial.visible = not quick_play.visible
	quick_start.text = "一键生成" if quick_play.visible else "完整生成"
	quick_web.visible = quick_play.visible
	quick_publish.visible = quick_play.visible
	_quick_hint.visible = not quick_play.visible
	for key in _progress_labels:
		var label: Label = _progress_labels[key]
		var button: UIButton = _progress_buttons[key]
		label.text = str(status.get(key, "—"))
		button.disabled = not enabled
		button.tooltip_text = "%s · %s" % [button.accessibility_name, label.text]
		button.accessibility_description = label.text


func set_plan(rows: Array) -> void:
	for child in plan_box.get_children():
		plan_box.remove_child(child)
		child.queue_free()
	_plan_panel.visible = not rows.is_empty()
	for r in rows:
		if typeof(r) != TYPE_ARRAY or (r as Array).size() < 2:
			continue
		var line: HBoxContainer = HBoxContainer.new()
		line.add_theme_constant_override("separation", UITheme.space(2))
		var k: Label = UITheme.label(str(r[0]), "text_muted", "font_size_hud")
		k.custom_minimum_size = Vector2(UITheme.px(48), 0)
		line.add_child(k)
		var v: Label = UITheme.label(str(r[1]), "text_primary", "font_size_hud")
		v.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		v.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		line.add_child(v)
		plan_box.add_child(line)


func set_inbox(resp: Dictionary) -> void:
	_inbox = resp
	var raw: Variant = resp.get("items", [])
	var items: Array = (raw as Array) if typeof(raw) == TYPE_ARRAY else []
	var listed: int = 0
	for it in items:
		if typeof(it) == TYPE_DICTIONARY:
			listed += int(it.get("count", 1)) if bool(it.get("group", false)) else 1
	var total: int = int(resp.get("count", listed))
	inbox_count_chip.text = str(total)
	inbox_count_chip.tone = "accent" if total > 0 else "neutral"
	for child in inbox_box.get_children():
		inbox_box.remove_child(child)
		child.queue_free()
	if total > listed:
		inbox_box.add_child(UITheme.label("还有 %d 处未列出，处理后自动补充" % (total - listed), "text_muted", "font_size_hud"))
	if total == 0:
		inbox_box.add_child(UIEmptyState.new("check-circle", "没有待确认事项"))
		return
	for it in items:
		if typeof(it) == TYPE_DICTIONARY:
			inbox_box.add_child(_make_row(it))


func _make_row(it: Dictionary) -> Control:
	if bool(it.get("group", false)):
		return _make_group(it)
	return _make_item_row(it)


func _make_group(it: Dictionary) -> Control:
	var wrap: VBoxContainer = VBoxContainer.new()
	wrap.add_theme_constant_override("separation", UITheme.space(1))
	var gid: String = str(it.get("id", ""))
	var open: bool = bool(_expanded.get(gid, false))
	var head: HBoxContainer = HBoxContainer.new()
	head.add_theme_constant_override("separation", UITheme.space(2))
	wrap.add_child(head)
	var fold: UIButton = UIButton.new("", "icon", "chevron-down" if open else "chevron-right")
	fold.tooltip_text = "展开逐条查看"
	fold.pressed.connect(func() -> void:
		_expanded[gid] = not bool(_expanded.get(gid, false))
		set_inbox(_inbox)
	)
	head.add_child(fold)
	var tone: String = str(LEVEL_TONE.get(str(it.get("level", "info")), "info"))
	var type_id: String = str(it.get("type", ""))
	head.add_child(UIChip.new(str(TYPE_LABEL.get(type_id, type_id if type_id != "" else "提示")), tone))
	var text: Label = UITheme.label(str(it.get("text", "")), "text_primary", "font_size_base")
	var members: Variant = it.get("members", [])
	if members is Array and members.size() < int(it.get("count", 0)):
		text.text += "\n仅列出前 %d 处，整组确认将处理全部 %d 处" % [members.size(), int(it.count)]
	text.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	text.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	head.add_child(text)
	var actions: Variant = it.get("actions", [])
	if typeof(actions) == TYPE_ARRAY:
		for a in actions:
			if typeof(a) == TYPE_DICTIONARY and str(a.get("id", "")) != "":
				var aid: String = str(a.get("id", ""))
				var btn: UIButton = UIButton.new(str(a.get("label", aid)), "secondary")
				btn.pressed.connect(func() -> void: inbox_action_requested.emit(gid, aid, it))
				head.add_child(btn)
	if open and members is Array:
		for m in members:
			if typeof(m) == TYPE_DICTIONARY:
				var indent: MarginContainer = MarginContainer.new()
				indent.add_theme_constant_override("margin_left", UITheme.px(28))
				indent.add_child(_make_item_row(m))
				wrap.add_child(indent)
	return wrap


func _make_item_row(it: Dictionary) -> Control:
	var row: HBoxContainer = HBoxContainer.new()
	row.add_theme_constant_override("separation", UITheme.space(2))
	var tone: String = str(LEVEL_TONE.get(str(it.get("level", "info")), "info"))
	var type_id: String = str(it.get("type", ""))
	row.add_child(UIChip.new(str(TYPE_LABEL.get(type_id, type_id if type_id != "" else "提示")), tone))
	var text: Label = UITheme.label(str(it.get("text", "")), "text_primary", "font_size_base")
	text.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	text.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	row.add_child(text)
	var actions: Variant = it.get("actions", [])
	if typeof(actions) == TYPE_ARRAY:
		for a in actions:
			if typeof(a) != TYPE_DICTIONARY:
				continue
			var aid: String = str(a.get("id", ""))
			if aid == "":
				continue
			var btn: UIButton = UIButton.new(str(a.get("label", aid)), "secondary")
			var item_id: String = str(it.get("id", ""))
			btn.pressed.connect(func() -> void: inbox_action_requested.emit(item_id, aid, it))
			row.add_child(btn)
	return row


func refresh_theme() -> void:
	UIInputStyle.apply(_brief_edit)
	UIInputStyle.apply(auto_exploration)
	auto_exploration.custom_minimum_size.y = UITheme.px(40)
	_layout_sections()
