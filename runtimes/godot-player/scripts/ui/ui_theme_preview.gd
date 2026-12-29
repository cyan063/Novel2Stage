class_name UIThemePreview
extends Control
## 主题预览卡：一屏展示“舞台一角”——背景、说话人名牌、对话框、选项与 HUD 的真实样式。
## 用于生成 assets.preview（每个主题一张 16:9 缩略图），并可被 Mod 管理器直接实例化显示。
## 画布与游戏设计分辨率一致（1920×1080），截图后缩放为 960×540 缩略图。

const CANVAS: Vector2 = Vector2(1920, 1080)


func _init() -> void:
	custom_minimum_size = CANVAS
	size = CANVAS
	clip_contents = true
	add_to_group(UITheme.GROUP)
	_build()


func _build() -> void:
	for ch in get_children():
		ch.queue_free()
	var bg: ColorRect = ColorRect.new()
	bg.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	var base: Color = UITheme.col("bg_primary")
	bg.color = base
	add_child(bg)

	var grad: TextureRect = TextureRect.new()
	grad.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	grad.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	grad.stretch_mode = TextureRect.STRETCH_SCALE
	grad.texture = VNStyle.make_vertical_scrim(
		UITheme.col("accent", 0.18), Color(base.r, base.g, base.b, 0.0)
	)
	add_child(grad)

	var vig: TextureRect = TextureRect.new()
	vig.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	vig.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	vig.stretch_mode = TextureRect.STRETCH_SCALE
	vig.texture = VNStyle.make_vignette_texture(Color(base.r * 0.3, base.g * 0.3, base.b * 0.3, float(UITheme.lay("vignette")) * 1.6))
	add_child(vig)

	var title: Label = UITheme.label(UITheme.theme_name, "text_primary", "font_size_title", true, "title")
	title.position = Vector2(90, 70)
	add_child(title)
	var sub: Label = UITheme.label("%s · %s" % [UITheme.theme_id, "light" if UITheme.is_light else "dark"], "text_muted", "font_size_hud")
	sub.position = Vector2(94, 70 + UITheme.fsize("font_size_title") + 14)
	add_child(sub)

	var chips: HBoxContainer = HBoxContainer.new()
	chips.add_theme_constant_override("separation", 8)
	chips.position = Vector2(90, 270)
	for tone in ["accent", "success", "warning", "danger", "info"]:
		chips.add_child(UIChip.new(tone, tone))
	add_child(chips)

	var badge: UIStatusBadge = UIStatusBadge.new()
	badge.position = Vector2(1100, 70)
	badge.size = Vector2(720, 40)
	badge.set_text("信任  3  ·  铁证已显")
	add_child(badge)

	var choice_col: VBoxContainer = VBoxContainer.new()
	choice_col.position = Vector2(1060, 230)
	choice_col.custom_minimum_size = Vector2(760, 0)
	choice_col.add_theme_constant_override("separation", 10)
	add_child(choice_col)
	var c1: UIButton = UIButton.new("1 · 取出断剑碎片，与沈青崖印证", "primary")
	c1.alignment = HORIZONTAL_ALIGNMENT_LEFT
	choice_col.add_child(c1)
	var c2: UIButton = UIButton.new("2 · 沉默不语，按住剑囊", "secondary")
	c2.alignment = HORIZONTAL_ALIGNMENT_LEFT
	choice_col.add_child(c2)

	var dlg: Control = UIDialogue.new()
	add_child(dlg)
	dlg.call("present", "dialogue", "苏映雪", UITheme.col("accent"))
	dlg.call("set_text", "「寒江风雪虽急，但既得《断剑残卷》印证，今夜定能与诸位同破此局。」")
	dlg.call("set_hint_visible", true)
	var dock: UIHudDock = UIHudDock.new()
	dock.set_items([
		{"id": "back", "label": "回退", "icon": "undo-2"},
		{"id": "auto", "label": "自动", "icon": "play"},
		{"id": "backlog", "label": "回看", "icon": "history"},
		{"id": "save", "label": "存签", "icon": "save"},
		{"id": "settings", "label": "设定", "icon": "settings"},
	])
	dlg.hud_slot.add_child(dock)


func refresh_theme() -> void:
	_build()