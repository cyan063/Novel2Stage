class_name UIGallery
extends Control
## `--shot-mode ui_gallery --theme <id>` 验收画廊：一屏展示全部组件、令牌与形态（设计文档 6.9.11）。
## 社区主题发布前应附该截图。

var _title: Label
var _sub: Label
var _modal: UIModal
var _bg: ColorRect


func _init() -> void:
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	add_to_group(UITheme.GROUP)
	_build()


func refresh_theme() -> void:
	if _bg == null:
		return
	_bg.color = UITheme.col("bg_primary")
	_title.add_theme_font_override("font", UITheme.font("title", true))
	_title.add_theme_font_size_override("font_size", UITheme.fsize("font_size_title") - 12)
	_title.add_theme_color_override("font_color", UITheme.col("text_primary"))
	_sub.add_theme_font_override("font", UITheme.font("body"))
	_sub.add_theme_font_size_override("font_size", UITheme.fsize())
	_sub.add_theme_color_override("font_color", UITheme.col("text_muted"))


func _section(title: String) -> VBoxContainer:
	var box: VBoxContainer = VBoxContainer.new()
	box.add_theme_constant_override("separation", UITheme.space(2))
	var lbl: Label = Label.new()
	lbl.text = title
	lbl.add_theme_font_override("font", UITheme.font("body", true))
	lbl.add_theme_font_size_override("font_size", UITheme.fsize("font_size_hud"))
	lbl.add_theme_color_override("font_color", UITheme.col("accent"))
	box.add_child(lbl)
	return box


func _panel_with(title: String, variant: String = "card") -> Array:
	var panel: UIPanel = UIPanel.new(variant)
	panel.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	var box: VBoxContainer = _section(title)
	panel.add_child(box)
	return [panel, box]


func _build() -> void:
	_bg = ColorRect.new()
	_bg.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	add_child(_bg)

	var margin: MarginContainer = MarginContainer.new()
	margin.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	for side in ["left", "right"]:
		margin.add_theme_constant_override("margin_" + side, 56)
	margin.add_theme_constant_override("margin_top", 36)
	margin.add_theme_constant_override("margin_bottom", 28)
	add_child(margin)

	var root: VBoxContainer = VBoxContainer.new()
	root.add_theme_constant_override("separation", UITheme.space(4))
	margin.add_child(root)

	var head: HBoxContainer = HBoxContainer.new()
	head.add_theme_constant_override("separation", UITheme.space(4))
	root.add_child(head)
	var title_box: VBoxContainer = VBoxContainer.new()
	title_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	head.add_child(title_box)
	_title = Label.new()
	_title.text = "%s" % UITheme.theme_name
	title_box.add_child(_title)
	_sub = Label.new()
	_sub.text = "UI Gallery · id=%s · %s · ui_api=%d" % [
		UITheme.theme_id, "light" if UITheme.is_light else "dark", UITheme.UI_API]
	title_box.add_child(_sub)
	var chip_box: VBoxContainer = VBoxContainer.new()
	chip_box.size_flags_vertical = Control.SIZE_SHRINK_BEGIN
	chip_box.add_theme_constant_override("separation", UITheme.space(2))
	head.add_child(chip_box)
	chip_box.add_child(UIChip.new("schema v2", "accent", "sparkles"))
	chip_box.add_child(UIChip.new("warnings: %d" % UITheme.warnings.size(),
		"warning" if UITheme.warnings.size() > 0 else "success",
		"alert-triangle" if UITheme.warnings.size() > 0 else "check"))

	var row1: HBoxContainer = HBoxContainer.new()
	row1.add_theme_constant_override("separation", UITheme.space(4))
	root.add_child(row1)

	var pair: Array = _panel_with("BUTTONS")
	row1.add_child(pair[0])
	var btn_row: HBoxContainer = HBoxContainer.new()
	btn_row.add_theme_constant_override("separation", UITheme.space(2))
	pair[1].add_child(btn_row)
	btn_row.add_child(UIButton.new("开始阅读", "primary", "play"))
	btn_row.add_child(UIButton.new("读取书签", "secondary", "bookmark"))
	btn_row.add_child(UIButton.new("跳过", "ghost", "skip-forward"))
	btn_row.add_child(UIButton.new("删除", "danger", "trash-2"))
	var btn_row2: HBoxContainer = HBoxContainer.new()
	btn_row2.add_theme_constant_override("separation", UITheme.space(2))
	pair[1].add_child(btn_row2)
	for ic in ["settings", "history", "save", "palette", "puzzle"]:
		var ib: UIButton = UIButton.new("", "icon", ic)
		btn_row2.add_child(ib)
	var link: UIButton = UIButton.new("了解主题制作", "link", "external-link")
	btn_row2.add_child(link)
	var disabled_btn: UIButton = UIButton.new("不可用", "primary")
	disabled_btn.disabled = true
	btn_row2.add_child(disabled_btn)

	var pair2: Array = _panel_with("CHIPS · PROGRESS · TOGGLE")
	row1.add_child(pair2[0])
	var chips: HBoxContainer = HBoxContainer.new()
	chips.add_theme_constant_override("separation", UITheme.space(2))
	pair2[1].add_child(chips)
	for tone in ["neutral", "accent", "success", "warning", "danger", "info"]:
		chips.add_child(UIChip.new(tone, tone))
	var prog: UIProgress = UIProgress.new()
	prog.value = 0.62
	pair2[1].add_child(prog)
	var prog2: UIProgress = UIProgress.new()
	prog2.indeterminate = true
	pair2[1].add_child(prog2)
	var tog_row: HBoxContainer = HBoxContainer.new()
	tog_row.add_theme_constant_override("separation", UITheme.space(3))
	pair2[1].add_child(tog_row)
	tog_row.add_child(UIToggle.new(true))
	tog_row.add_child(UIToggle.new(false))
	var seg: UISegmented = UISegmented.new(["全屏", "窗口", "无边框"], 1)
	tog_row.add_child(seg)

	var row2: HBoxContainer = HBoxContainer.new()
	row2.add_theme_constant_override("separation", UITheme.space(4))
	root.add_child(row2)

	var pair3: Array = _panel_with("PANELS", "elevated")
	row2.add_child(pair3[0])
	var inset: UIPanel = UIPanel.new("inset")
	var inset_lbl: Label = Label.new()
	inset_lbl.text = "inset 面板：用于输入区与预览区。\n十一字仍须保证足够对比度。"
	inset_lbl.add_theme_font_override("font", UITheme.font("body"))
	inset_lbl.add_theme_font_size_override("font_size", UITheme.fsize())
	inset_lbl.add_theme_color_override("font_color", UITheme.col("text_primary"))
	inset.add_child(inset_lbl)
	pair3[1].add_child(inset)
	var input: LineEdit = LineEdit.new()
	input.placeholder_text = "输入框 input…"
	input.add_theme_stylebox_override("normal", UITheme.style("input"))
	input.add_theme_stylebox_override("focus", UITheme.style("input:focus"))
	input.add_theme_font_override("font", UITheme.font("body"))
	input.add_theme_font_size_override("font_size", UITheme.fsize())
	input.add_theme_color_override("font_color", UITheme.col("text_primary"))
	input.add_theme_color_override("font_placeholder_color", UITheme.col("text_muted"))
	pair3[1].add_child(input)

	var pair4: Array = _panel_with("EMPTY STATE · TOAST")
	row2.add_child(pair4[0])
	pair4[1].add_child(UIEmptyState.new("library", "还没有作品", "导入一部小说，开始你的第一幕。", "导入新小说"))

	var pair5: Array = _panel_with("DIALOGUE · NAME PLATE · CHOICE")
	pair5[0].size_flags_horizontal = Control.SIZE_EXPAND_FILL
	root.add_child(pair5[0])
	var plate_row: HBoxContainer = HBoxContainer.new()
	plate_row.add_theme_constant_override("separation", UITheme.space(4))
	pair5[1].add_child(plate_row)
	var dlg: PanelContainer = PanelContainer.new()
	dlg.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	var dsb: StyleBox = UITheme.style("panel.card")
	dlg.add_theme_stylebox_override("panel", dsb)
	var dvb: VBoxContainer = VBoxContainer.new()
	dlg.add_child(dvb)
	var plate: Label = Label.new()
	plate.text = "苏映雪"
	plate.add_theme_font_override("font", UITheme.font("name", true))
	plate.add_theme_font_size_override("font_size", UITheme.fsize("font_size_name") - 4)
	plate.add_theme_color_override("font_color", UITheme.col("accent"))
	dvb.add_child(plate)
	var line: Label = Label.new()
	line.text = "「寒江风雪虽急，但既得《断剑残卷》印证，今夜定能与诸位同破此局。」"
	line.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	line.add_theme_font_override("font", UITheme.font("body"))
	line.add_theme_font_size_override("font_size", UITheme.fsize("font_size_dialogue") - 6)
	line.add_theme_color_override("font_color", UITheme.col("text_primary"))
	dvb.add_child(line)
	plate_row.add_child(dlg)
	var choices: VBoxContainer = VBoxContainer.new()
	choices.add_theme_constant_override("separation", UITheme.space(2))
	choices.custom_minimum_size = Vector2(420, 0)
	plate_row.add_child(choices)
	var c1: UIButton = UIButton.new("1 · 取出断剑碎片，与沈青崖印证", "primary")
	c1.alignment = HORIZONTAL_ALIGNMENT_LEFT
	choices.add_child(c1)
	var c2: UIButton = UIButton.new("2 · 沉默不语，按住剑囊", "secondary")
	c2.alignment = HORIZONTAL_ALIGNMENT_LEFT
	choices.add_child(c2)

	var layout_lbl: Label = Label.new()
	var parts: PackedStringArray = PackedStringArray()
	for key in UITheme.DEFAULT_LAYOUT.keys():
		parts.append("%s=%s" % [key, str(UITheme.lay(key))])
	layout_lbl.text = "layout · " + " · ".join(parts)
	layout_lbl.add_theme_font_override("font", UITheme.font("mono"))
	layout_lbl.add_theme_font_size_override("font_size", UITheme.fsize("font_size_hud") - 2)
	layout_lbl.add_theme_color_override("font_color", UITheme.col("text_muted"))
	layout_lbl.autowrap_mode = TextServer.AUTOWRAP_ARBITRARY
	root.add_child(layout_lbl)

	refresh_theme()