extends UIModal

signal confirmed(chapters: bool, portraits: bool)
signal settings_requested

var chapters := CheckBox.new()
var portraits := CheckBox.new()
var total := UITheme.label("", "text_primary", "font_size_base", true)
var submit: UIButton
var _text_quote: String
var _image_cost: float
var _chapter_action: String
var _portrait_action: String
var _masters: Dictionary
var _looks := CheckBox.new()
var _tier := OptionButton.new()
var _breakdown: Label
var _count := 0
var _redo := false
var backgrounds := CheckBox.new()
var illustrations := CheckBox.new()
var _targets: Dictionary
var _cg_choices := {}


func _init(plan: Dictionary, offline: bool, follow_up: bool) -> void:
	var art: Dictionary = plan.get("art_plan", {})
	var has_plan := int(art.get("chapter_count", 0)) > 0
	var scoped: bool = plan.masters.has("chapter_ids")
	super._init("所选章节美术" if scoped else ("确认素材费用" if follow_up else "一键生成"), "选择制作范围，生成成功后自动选用并应用。", "sparkles", Vector2(720, 720), true)
	_targets = art.get("targets", {"background": {}, "cg": {}})
	if has_plan:
		body.add_theme_constant_override("separation", UITheme.space(2))
	var redo_story := plan.has("redo_chapters")
	var redo_art: bool = plan.masters.has("redo")
	var story: Dictionary = plan.get("redo_chapters", plan)
	var count: int = story.chapter_indices.size()
	var masters: Dictionary = plan.masters.get("redo", plan.masters)
	_masters = masters
	_redo = redo_art
	var looks: Array = masters.get("outfits", [])
	var images: int = masters.characters.size() + looks.size()
	_text_quote = "离线生成 · 文本费用 ¥0" if offline else "按字数粗估 ¥%.4f" % float(story.text.amount)
	if scoped:
		chapters.disabled = true
		chapters.hide()
		body.add_child(chapters)
		_hint("只补所选章节的素材，不重做剧本。共享素材会同步用于其他章节。")
	else:
		_chapter_action = ("重新生成 %d 章" if redo_story else "生成 %d 章") % count
		var chapter_count := int(plan.get("total_chapters", 0))
		chapters.text = "全部章节" if redo_story else "继续生成全部剩余章节"
		if chapter_count == 1 and not redo_story:
			chapters.text = "生成全文 · 只识别到 1 章"
		elif not redo_story and plan.get("starter_title"):
			chapters.text = "先做一章 · " + str(plan.starter_title).left(24)
			chapters.tooltip_text = str(plan.starter_title)
			chapters.clip_text = true
		chapters.disabled = count == 0
		chapters.button_pressed = count > 0 and not redo_story and not follow_up
		_option(chapters, redo_story, "将替换全部章节的生成结果，保留原文。")
		var source: String = "离线生成，不调用在线模型" if offline else "%s · %s" % [plan.model, _text_quote]
		var brief_chars := int(story.get("brief_chars", 0))
		if chapter_count > 0:
			_hint("全书 %d 章 · %d 字" % [chapter_count, int(plan.total_chars)])
		_hint("%s · %d 字 · %s" % [_chapter_action, story.text.units - brief_chars, source] if count else "暂无可生成的章节")
		if count and not offline:
			_hint("模型会分阶段处理原文。实际 token 用量还包含提示词和输出，可在连接中心填写输入、输出单价。")
		if chapter_count == 1:
			_hint("若原稿有多章，请先核对导入时的分章方式。")
		if count and brief_chars and not offline:
			_hint("本次生成全书。费用含简介提炼，短篇可能发送全文。")
		elif not redo_story and plan.get("starter_title") and chapter_count != 1:
			_hint("先看这一章的演出效果。可在「章节」页选其他章节或批量生成。")

	if has_plan:
		var label := "美术制作计划 · 所选 %d 章" if scoped else "美术制作计划 · 当前作品 %d 章"
		var heading := UITheme.label(label % art.chapter_count, "text_primary", "font_size_base", true)
		heading.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		body.add_child(heading)
		body.add_child(preload("res://scripts/workshop/art_plan.gd").breakdown(art))
		for warning in masters.get("stage_warnings", []):
			_hint("⚠ " + str(warning))
	elif not art.is_empty():
		_hint("章节生成后，按实际出场统计定妆、表情、背景、剧情 CG 与信物插图。")
	portraits.text = "人物定妆照"
	if not masters.get("character_names", []).is_empty():
		_hint("本次定妆 · " + "、".join(masters.character_names))
	var needs_setup: bool = masters.backend == "none"
	portraits.disabled = needs_setup or masters.needs_framing or (not images and plan.chapter_indices.is_empty())
	portraits.button_pressed = (follow_up or plan.chapter_indices.is_empty()) and not portraits.disabled and not redo_art and images > 0
	_option(portraits, redo_art, "将替换所选的未锁定定妆照。只补表情可在下方单独选择。")
	_looks.text = "包含剧情造型（%d 张）" % looks.size()
	_looks.tooltip_text = "\n".join(masters.get("outfit_names", []))
	_looks.button_pressed = true
	_looks.visible = not looks.is_empty()
	_looks.toggled.connect(func(_on: bool) -> void: _update())
	UIInputStyle.apply(_looks)
	_tier.add_item("不生成表情差分")
	_tier.add_item("补主角和关键人物的缺失表情")
	_tier.add_item("补全部剧情缺失表情")
	_tier.visible = not masters.get("expressions", {}).get("all", []).is_empty()
	_tier.disabled = not masters.get("supports_reference", true)
	_tier.item_selected.connect(func(index: int) -> void:
		if _redo:
			portraits.set_pressed_no_signal(index > 0)
		_update()
	)
	var options := HFlowContainer.new()
	options.add_child(_looks)
	options.add_child(_tier)
	options.visible = not portraits.disabled and (_looks.visible or _tier.visible)
	body.add_child(options)
	backgrounds.text = "场景背景 · 补缺 %d 张" % _targets.background.size() if has_plan else "场景背景"
	backgrounds.tooltip_text = "\n".join(_targets.background.values())
	var items: Dictionary = _targets.get("item", {})
	illustrations.text = "CG 与信物 · 可选 %d 张" % [_targets.cg.size() + items.size()] if has_plan else "剧情 CG 与信物插图"
	illustrations.clip_text = true
	backgrounds.disabled = needs_setup or (_targets.background.is_empty() and (count == 0 or redo_story))
	illustrations.disabled = needs_setup or (_targets.cg.is_empty() and items.is_empty() and (count == 0 or redo_story))
	_option(backgrounds, false, "")
	_option(illustrations, false, "")
	var choices := VBoxContainer.new()
	choices.visible = false
	body.add_child(choices)
	illustrations.toggled.connect(func(on: bool) -> void: choices.visible = on)
	for key in _targets.cg.keys() + items.keys():
		var box := CheckBox.new()
		var label := str(items[key] if items.has(key) else _targets.cg[key])
		box.text = ("" if items.has(key) else "CG · ") + label.replace("\n", " ").left(28)
		box.clip_text = true
		box.tooltip_text = label
		box.button_pressed = not items.has(key)
		box.toggled.connect(func(_on: bool) -> void: _update())
		UIInputStyle.apply(box)
		choices.add_child(box)
		_cg_choices[key] = box
	_hint("背景和插图每项生成 1 张。建议先做定妆照，确认画风后再补其余素材。")
	if not images and plan.chapter_indices.is_empty():
		_hint("当前没有可生成的定妆照")
	elif masters.needs_framing:
		_hint("作品已设置构图参考，请到「素材 → 人物立绘」逐张校准并选用。")
	elif needs_setup:
		_hint("参考单价 ¥%.4f / 张。先在连接中心配置生图服务。" % masters.estimate.unit_price)
	elif images:
		_breakdown = UITheme.label("", "text_muted", "font_size_hud")
		_breakdown.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		body.add_child(_breakdown)
		if _tier.disabled and (looks or _tier.visible):
			_hint("当前后端不支持参考图，换装后人脸可能有差异，表情差分已停用。")
	else:
		_hint("章节完成后按角色和实际出场的造型重新估算，约 ¥%.4f / 张。" % masters.estimate.unit_price)
	total.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	total.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	_layout.add_child(total)
	_layout.move_child(total, footer.get_index())
	_hint("默认只补缺项。重做会替换已有结果，费用以服务商账单为准。")
	var settings := add_footer_button("连接中心", "ghost", "settings")
	settings.pressed.connect(func() -> void:
		close()
		settings_requested.emit()
	)
	submit = add_footer_button("确认生成", "primary", "sparkles")
	if chapters.disabled and portraits.disabled and backgrounds.disabled and illustrations.disabled:
		total.text = "当前没有可提交的任务。"
		submit.text = "返回章节" if scoped else "返回概览"
		submit.pressed.connect(close)
		return
	submit.pressed.connect(_confirm_generation)
	_update()


func _option(box: CheckBox, done: bool, warning: String) -> void:
	UIInputStyle.apply(box)
	var title := box.text
	if done:
		box.text += " · 已完成"
	var tone := "success" if done else "accent"
	for state in ["normal", "hover", "pressed", "hover_pressed", "disabled"]:
		var selected: bool = state in ["pressed", "hover_pressed"]
		var props := {"pad_h": UITheme.space(3), "pad_v": UITheme.space(2)}
		if done or selected:
			props.bg = UITheme.col(tone, 0.25 if selected else 0.16)
			props.border = UITheme.col("accent" if selected else tone, 0.9 if selected or state == "hover" else 0.5)
		box.add_theme_stylebox_override(state, UITheme.style_with("button.secondary:" + state, props))
	body.add_child(box)
	box.toggled.connect(func(checked: bool) -> void:
		if done and checked:
			box.set_pressed_no_signal(false)
			_confirm(box, "重新生成" + title + "？", warning + "\n提交前还会核对费用。", "确认重选", func() -> void:
				box.set_pressed_no_signal(true)
				_update()
			)
		else:
			_update()
	)


func _confirm_generation() -> void:
	var story := chapters.button_pressed
	var art := portraits.button_pressed or backgrounds.button_pressed or illustrations.button_pressed
	var action := _chapter_action if story else _portrait_action
	_confirm(submit, "确认开始生成？", action + "\n" + total.text, "开始生成", func() -> void:
		submit.disabled = true
		close()
		confirmed.emit(story, art)
	)


func _confirm(trigger: Control, title: String, message: String, action: String, accept: Callable) -> void:
	var dialog := UIModal.new(title, "", "sparkles", Vector2(500, 210), true)
	var detail := UITheme.label(message, "text_primary")
	detail.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	dialog.body.add_child(detail)
	var cancel := dialog.add_footer_button("取消")
	cancel.pressed.connect(dialog.close)
	var proceed := dialog.add_footer_button(action, "primary")
	proceed.pressed.connect(func() -> void:
		proceed.disabled = true
		dialog.close()
		accept.call()
	)
	card.focus_behavior_recursive = Control.FOCUS_BEHAVIOR_DISABLED
	dialog.closed.connect(func() -> void: card.focus_behavior_recursive = Control.FOCUS_BEHAVIOR_INHERITED)
	dialog.restore_focus_on_close(trigger)
	dialog.closed.connect(dialog.queue_free)
	add_child(dialog)
	dialog.open()
	cancel.grab_focus()


func _hint(message: String) -> void:
	var label := UITheme.label(message, "text_muted", "font_size_hud")
	label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	body.add_child(label)


func selected_plan() -> Dictionary:
	var plan := _masters.duplicate(true)
	plan.selection = {"outfits": _looks.button_pressed, "expressions": ["none", "key", "all"][_tier.selected], "count": _count}
	return plan


func media_batches() -> Array:
	var batches := []
	if backgrounds.button_pressed and not _targets.background.is_empty():
		batches.append(_targets.background.keys())
	if illustrations.button_pressed:
		for key in _cg_choices:
			if _cg_choices[key].button_pressed:
				batches.append([key])
	return batches


func _update() -> void:
	var edits_only := _redo and _tier.selected != 0
	_looks.disabled = edits_only
	var base: int = 0 if edits_only else _masters.characters.size()
	var variants: int = _masters.get("outfits", []).size() if _looks.button_pressed and not edits_only else 0
	var expressions: Dictionary = _masters.get("expressions", {})
	var edits := 0
	for key in expressions.get(["none", "key", "all"][_tier.selected], []):
		if _looks.button_pressed or not key in expressions.get("dependent", []):
			edits += 1
	_count = base + variants + edits
	var bg_count: int = _targets.background.size() if backgrounds.button_pressed else 0
	var batches := media_batches()
	var item_count := 0
	for batch in batches:
		if _targets.get("item", {}).has(batch[0]):
			item_count += 1
	var cg_count := batches.size() - int(bg_count > 0) - item_count
	var image_count := (_count if portraits.button_pressed else 0) + bg_count + cg_count + item_count
	_image_cost = image_count * float(_masters.estimate.unit_price)
	var action := "仅补表情" if edits_only else ("重新生成" if _redo else "补齐")
	_portrait_action = "%s · 默认 %d + 造型 %d + 表情 %d" % [action, base, variants, edits] if portraits.button_pressed else "仅补缺项"
	_portrait_action += " · 背景 %d + CG %d + 信物 %d，共 %d 张" % [bg_count, cg_count, item_count, image_count]
	var story := chapters.button_pressed
	var art := portraits.button_pressed or backgrounds.button_pressed or illustrations.button_pressed
	if _breakdown != null:
		_breakdown.visible = art
		_breakdown.text = _portrait_action if image_count else "所选范围没有可补的图片。"
	submit.disabled = not story and (not image_count or (portraits.button_pressed and not _count))
	submit.text = "先生成章节" if story and art else "确认生成"
	if story and art:
		total.text = _text_quote + "，章节完成后再确认素材费用。"
	elif submit.disabled:
		total.text = "请先生成章节，识别角色后再补图。" if art else "请选择要生成的内容"
	else:
		total.text = _text_quote if story else "本次选择 %d 张 · 预计 ¥%.4f" % [image_count, _image_cost]
