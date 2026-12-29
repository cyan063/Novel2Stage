extends RefCounted


static func render(container: VBoxContainer, entries: Array, prefs: Dictionary) -> void:
	for ch in container.get_children():
		ch.queue_free()
	if entries.is_empty():
		container.add_child(UIEmptyState.new("scroll-text", "还没有可回看的对话", "继续阅读后，这里会记录每一句对白。"))
	var reading_scale: float = clampf(float(prefs.get("ui_scale", 1.0)), 0.80, 1.40)
	var family: String = prefs["dialogue_font_family"]
	var color: String = prefs["dialogue_font_color"]
	var text_color: Color = Color.from_string(color, UITheme.theme_color("text_primary"))
	var name_size: int = maxi(13, roundi(UITheme.reading_fsize("font_size_base") * reading_scale))
	var text_size: int = maxi(15, roundi((UITheme.reading_fsize("font_size_base") + UITheme.px(5)) * reading_scale))
	var name_width: float = UITheme.px(100)
	for item in entries:
		var row_card: UIPanel = UIPanel.new("inset")
		var hb: HBoxContainer = HBoxContainer.new()
		hb.add_theme_constant_override("separation", UITheme.space(4))
		row_card.add_child(hb)
		var speaker: Label = Label.new()
		speaker.text = str(item.get("speaker", ""))
		speaker.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		speaker.custom_minimum_size.x = name_width
		speaker.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
		speaker.add_theme_font_override("font", UITheme.reading_font("name", true, family))
		speaker.add_theme_font_size_override("font_size", name_size)
		speaker.add_theme_color_override("font_color", Color.from_string(color, UITheme.col("accent")))
		hb.add_child(speaker)
		var txt_col: VBoxContainer = VBoxContainer.new()
		txt_col.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		txt_col.add_theme_constant_override("separation", UITheme.space(1))
		var mode: String = prefs.get("reading_track", "stage_condensed")
		var stage_line: String = str(item.get("stage_text", item.get("text", "")))
		var verb_line: String = str(item.get("verbatim_text", stage_line))
		var shown_line: String = verb_line if mode == "faithful" else stage_line
		if mode == "stage_brief":
			shown_line = str(item.get("brief_text", stage_line))
		if shown_line.is_empty():
			shown_line = "〔舞台演出〕"
		var txt_l: Label = Label.new()
		txt_l.text = shown_line
		txt_l.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		txt_l.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		txt_l.add_theme_font_override("font", UITheme.reading_font("body", false, family))
		txt_l.add_theme_font_size_override("font_size", text_size)
		var line_color: Color = text_color
		if speaker.text == "" and color == "":
			line_color = text_color.lerp(UITheme.col("text_muted"), 0.18)
		txt_l.add_theme_color_override("font_color", line_color)
		txt_col.add_child(txt_l)
		if verb_line != "" and verb_line != shown_line:
			var orig_l: Label = Label.new()
			orig_l.text = "原著：" + verb_line
			orig_l.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
			orig_l.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			orig_l.add_theme_font_override("font", UITheme.reading_font("body", false, family))
			orig_l.add_theme_font_size_override("font_size", maxi(12, text_size - 3))
			orig_l.add_theme_color_override("font_color", UITheme.col("text_muted"))
			txt_col.add_child(orig_l)
		hb.add_child(txt_col)
		container.add_child(row_card)
