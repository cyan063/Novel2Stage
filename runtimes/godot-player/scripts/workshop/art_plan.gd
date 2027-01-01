extends UIModal

signal price_requested
signal chapters_requested

const CATEGORIES := {"portrait": "定妆照", "outfit": "剧情换装", "background": "场景背景", "cg": "剧情 CG", "item": "信物插图"}
const EXPRESSION_CN = preload("res://scripts/workshop/assets_page.gd").EXPRESSION_CN


func _init(plan: Dictionary) -> void:
	var ready := int(plan.chapter_count) > 0
	var subtitle := "统计已加入作品的 %d 章。查看计划不会生成图片。" % plan.chapter_count if ready else ""
	super._init("美术制作计划", subtitle, "image", Vector2(720, 620 if ready else 220), true)
	if ready:
		body.add_child(breakdown(plan))
		var price := add_footer_button("设置单价", "secondary", "wallet")
		price.pressed.connect(func() -> void:
			close()
			price_requested.emit()
		)
	else:
		body.add_child(_note("生成章节并加入作品后，可核对人物、表情、背景、剧情 CG 和信物插图的数量与预估费用。"))
		var chapters := add_footer_button("选择章节", "secondary", "book-open")
		chapters.pressed.connect(func() -> void:
			close()
			chapters_requested.emit()
		)
	add_footer_button("关闭", "primary").pressed.connect(close)


static func breakdown(plan: Dictionary) -> UIPanel:
	var panel := UIPanel.new("inset", {"pad_h": mini(UITheme.space(4), 18), "pad_v": UITheme.space(3)})
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", UITheme.space(2))
	panel.add_child(box)
	var headline := HFlowContainer.new()
	box.add_child(headline)
	var count := UITheme.label("共需 %d 张  ·  待补 %d 张" % [plan.total, plan.missing], "text_primary", "font_size_base", true)
	count.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	headline.add_child(count)
	headline.add_child(UITheme.label("预计补齐费用 %s" % _money(plan.estimate.amount), "accent", "font_size_base", true))
	box.add_child(HSeparator.new())
	var grid := GridContainer.new()
	grid.columns = 5
	grid.add_theme_constant_override("h_separation", mini(UITheme.space(3), 12))
	grid.add_theme_constant_override("v_separation", UITheme.space(1))
	box.add_child(grid)
	_row(grid, ["素材", "需求", "已有", "待补", "补齐费用"], true)
	for kind in CATEGORIES:
		if not plan.categories.has(kind):
			continue
		var item: Dictionary = plan.categories[kind]
		var total := int(item.total)
		var missing := int(item.missing)
		_row(grid, [CATEGORIES[kind], total, total - missing, missing, _money(item.amount)])
	box.add_child(HSeparator.new())
	if plan.estimate.unit_price == null:
		box.add_child(_note("未设置生图单价，无法估算费用。可在连接中心的「预算与单价」填写每张价格。"))
	else:
		var saved: float = plan.get("saved_amount", float(plan.full_amount) - float(plan.estimate.amount))
		box.add_child(_note("估算单价 %s / 张  ·  从零制作 %s  ·  复用 %d 张，预计省 %s" % [_money(plan.estimate.unit_price), _money(plan.full_amount), int(plan.total) - int(plan.missing), _money(saved)]))
	if plan.get("image_totals", {}):
		box.add_child(_note("本作已记录的生图费用" + receipt_text([plan.image_totals])))
	var edits: Dictionary = plan.get("expressions", {})
	if not edits.is_empty() and int(edits.all.units):
		var hint := "表情差分另选  ·  主角与关键人物 %d 张 %s  /  全部 %d 张 %s" % [edits.key.units, _money(edits.key.amount), edits.all.units, _money(edits.all.amount)]
		if not edits.supported:
			hint += "\n需要支持参考图的生图服务。"
		box.add_child(_note(hint))
	box.add_child(_note("每项按 1 张估算，表情、额外候选和重绘另计。路人默认不定妆，可在「素材 → 人物立绘」调整定位。"))
	if plan.has("names"):
		var lines := PackedStringArray(["已加入章节  ·  " + "、".join(plan.chapters)])
		for kind in CATEGORIES:
			var names: Array = plan.names.get(kind, [])
			if not names.is_empty():
				lines.append("待补%s  ·  %s" % [CATEGORIES[kind], "、".join(names)])
		var expressions := PackedStringArray()
		for edit in edits.get("names", []):
			expressions.append("%s · %s" % [edit.name, EXPRESSION_CN.get(edit.expression, edit.expression)])
		if not expressions.is_empty():
			lines.append("可选表情  ·  " + "、".join(expressions))
		if not plan.extras.is_empty():
			lines.append("免定妆路人  ·  " + "、".join(plan.extras))
		lines.append("同一地点只计一张背景。已选用或锁定的图片计入已有，借用其他造型的立绘仍需补齐。")
		var details := _note("\n".join(lines))
		details.hide()
		var toggle := UIButton.new("查看章节与待补明细", "ghost")
		toggle.pressed.connect(func() -> void:
			details.visible = not details.visible
			toggle.text = "收起明细" if details.visible else "查看章节与待补明细"
		)
		box.add_child(toggle)
		box.add_child(details)
	return panel


static func receipt_text(receipts: Array) -> String:
	var reported := 0.0
	var estimated := 0.0
	var saved := 0.0
	var actual_units := 0
	var estimated_units := 0
	var unpriced_units := 0
	var cached_units := 0
	var savings_known := true
	for receipt in receipts:
		reported += float(receipt.get("reported_cny", 0))
		estimated += float(receipt.get("estimated_cny", 0))
		if receipt.get("saved_cny") != null:
			saved += float(receipt.saved_cny)
		elif receipt.get("cached_units", 0):
			savings_known = false
		actual_units += int(receipt.get("reported_units", 0))
		estimated_units += int(receipt.get("estimated_units", 0))
		unpriced_units += int(receipt.get("unpriced_units", 0))
		cached_units += int(receipt.get("cached_units", 0))
	var message := ""
	if actual_units and estimated_units and not unpriced_units:
		message += " · 合计约 " + _money(reported + estimated)
	if actual_units:
		message += " · 回执 %d 张 %s" % [actual_units, _money(reported)]
	if estimated_units:
		message += " · 估算 %d 张 %s" % [estimated_units, _money(estimated)]
	if unpriced_units:
		message += " · %d 张费用未知，请核对服务商账单" % unpriced_units
	if cached_units:
		message += " · 缓存 %d 张" % cached_units
		if savings_known:
			message += "，预计省 " + _money(saved)
	return message


static func _row(grid: GridContainer, cells: Array, header: bool = false) -> void:
	for i in cells.size():
		var color := "text_muted" if header else "text_primary"
		if not header and i == 3 and cells[i] > 0:
			color = "accent"
		var cell := UITheme.label(str(cells[i]), color, "font_size_hud", not header and i == 0)
		cell.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		if i > 0:
			cell.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
		grid.add_child(cell)


static func _money(amount: Variant) -> String:
	if amount == null:
		return "未知"
	return "¥%.2f" % amount if is_equal_approx(amount, snappedf(amount, 0.01)) else "¥%.4f" % amount


static func _note(message: String) -> Label:
	var label := UITheme.label(message, "text_muted", "font_size_hud")
	label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	return label
