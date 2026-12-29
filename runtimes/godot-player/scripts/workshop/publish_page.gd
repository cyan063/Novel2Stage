extends UIPanel
## 概览内的发布检查与操作，检查项由服务端给出。

signal play_requested
signal web_requested
signal export_requested
signal check_jump_requested(page: String)

const LEVEL_ICON: Dictionary = {"ok": "check-circle", "info": "info", "warning": "alert-triangle", "error": "x-circle"}
const LEVEL_TONE: Dictionary = {"ok": "success", "info": "info", "warning": "warning", "error": "danger"}

var checks_box: VBoxContainer
var play_btn: UIButton
var web_btn: UIButton
var export_btn: UIButton
var summary_lbl: Label


func _init() -> void:
	super._init("card", {"pad_h": float(UITheme.space(4)), "pad_v": float(UITheme.space(3))})
	var col: VBoxContainer = VBoxContainer.new()
	col.add_theme_constant_override("separation", UITheme.space(2))
	add_child(col)
	col.add_child(UITheme.label("发布与导出", "text_primary", "font_size_base", true, "title"))
	var actions := HFlowContainer.new()
	actions.add_theme_constant_override("h_separation", UITheme.space(2))
	actions.add_theme_constant_override("v_separation", UITheme.space(2))
	col.add_child(actions)
	play_btn = UIButton.new("桌面试玩", "secondary", "monitor")
	play_btn.disabled = true
	play_btn.pressed.connect(func() -> void: play_requested.emit())
	actions.add_child(play_btn)
	web_btn = UIButton.new("网页试玩", "secondary", "external-link")
	web_btn.disabled = true
	web_btn.pressed.connect(func() -> void: web_requested.emit())
	actions.add_child(web_btn)
	export_btn = UIButton.new("发布游戏", "primary", "rocket")
	export_btn.disabled = true
	export_btn.pressed.connect(func() -> void: export_requested.emit())
	actions.add_child(export_btn)
	summary_lbl = UITheme.label("", "text_muted", "font_size_hud")
	summary_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	col.add_child(summary_lbl)
	checks_box = VBoxContainer.new()
	checks_box.add_theme_constant_override("separation", UITheme.space(1))
	col.add_child(checks_box)


func set_checks(resp: Dictionary) -> void:
	for child in checks_box.get_children():
		checks_box.remove_child(child)
		child.queue_free()
	var raw: Variant = resp.get("checks", [])
	var checks: Array = (raw as Array) if typeof(raw) == TYPE_ARRAY else []
	var errors: int = 0
	var warnings: int = 0
	for c in checks:
		if typeof(c) != TYPE_DICTIONARY:
			continue
		var level: String = str(c.get("level", "info"))
		if level == "error":
			errors += 1
		elif level == "warning":
			warnings += 1
		checks_box.add_child(_make_row(c, level))
	if checks.is_empty():
		summary_lbl.text = str(resp.get("status_text", ""))
	elif errors > 0:
		summary_lbl.text = "有 %d 项必须处理，处理前无法发布" % errors
	elif warnings > 0:
		summary_lbl.text = "有 %d 项建议处理，仍可导出" % warnings
	else:
		summary_lbl.text = "全部检查通过"
	play_btn.disabled = not bool(resp.get("playable", false))
	web_btn.disabled = play_btn.disabled
	export_btn.disabled = play_btn.disabled or errors > 0


func _make_row(c: Dictionary, level: String) -> Control:
	var row: HBoxContainer = HBoxContainer.new()
	row.add_theme_constant_override("separation", UITheme.space(2))
	var tone: String = str(LEVEL_TONE.get(level, "info"))
	row.add_child(UIIcon.new(str(LEVEL_ICON.get(level, "info")), tone, 18))
	var text: Label = UITheme.label(str(c.get("text", "")), "text_primary", "font_size_base")
	text.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	text.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	row.add_child(text)
	var page: String = str(c.get("page", ""))
	if page != "" and level != "ok":
		var go: UIButton = UIButton.new("去处理", "ghost")
		go.pressed.connect(func() -> void: check_jump_requested.emit(page))
		row.add_child(go)
	return row
