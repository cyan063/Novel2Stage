extends UIModal

signal save_requested(payload: Dictionary)

const MAX_VISITS = 128
var _candidate: Dictionary
var _locations: Array
var _characters: Array
var _rows: Array[Dictionary] = []
var _entries: VBoxContainer
var _add: UIButton
var _save: UIButton
var _status: Label


func _init(candidate: Dictionary, locations: Array, characters: Array) -> void:
	super._init("地图探索入口", "点击头像进入对话，结束后回到地图。", "map", Vector2(940, 780))
	_candidate = candidate
	_locations = locations
	_characters = characters
	var context := UITheme.label(
		"入口前　%s\n接回处　%s" % [candidate["before_text"], candidate["after_text"]],
		"text_muted", "font_size_hud"
	)
	context.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	body.add_child(context)

	_entries = VBoxContainer.new()
	_entries.add_theme_constant_override("separation", UITheme.space(3))
	body.add_child(_entries)
	_add = UIButton.new("添加人物对话", "secondary", "plus")
	_add.pressed.connect(func() -> void: _append_visit({}))
	body.add_child(_add)
	_status = UITheme.label("", "text_muted", "font_size_hud")
	_status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	body.add_child(_status)
	_save = add_footer_button("保存并应用", "primary", "check")
	_save.pressed.connect(_submit)

	var visits: Array = candidate.get("visits", [])
	for visit in visits:
		_append_visit(visit, false)
	_refresh_prerequisites()
	if visits.is_empty() and not _locations.is_empty() and not _characters.is_empty():
		_append_visit({})
	set_status("每行填写一句台词。移除所有对话可删除此入口。" if not _rows.is_empty() else "需要可用的人物和地点。")


func _append_visit(visit: Dictionary, refresh: bool = true) -> void:
	var row := VBoxContainer.new()
	_entries.add_child(row)
	var choices := HBoxContainer.new()
	row.add_child(choices)
	var location: OptionButton = _picker(choices, _locations, "name",
		str(visit.get("location_id", _candidate.get("before_location_id", ""))))
	var suggestions: Array = _candidate.get("suggested_characters", [])
	var default_character: String = str(suggestions[0]) if not suggestions.is_empty() else ""
	var character: OptionButton = _picker(choices, _characters, "display_name",
		str(visit.get("character_id", default_character)))
	var label := LineEdit.new()
	label.placeholder_text = "事件标题（可选）"
	label.text = str(visit.get("label", ""))
	label.max_length = 80
	label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	choices.add_child(label)
	var remove := UIButton.new("移除", "tertiary", "trash")
	choices.add_child(remove)
	var gate := HBoxContainer.new()
	row.add_child(gate)
	gate.add_child(UITheme.label("开启条件", "text_muted", "font_size_hud"))
	var prerequisite := OptionButton.new()
	prerequisite.fit_to_longest_item = false
	prerequisite.clip_text = true
	prerequisite.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	gate.add_child(prerequisite)
	var dialogue := TextEdit.new()
	dialogue.placeholder_text = "填写人物台词，每行一句"
	dialogue.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	dialogue.custom_minimum_size.y = UITheme.px(92)
	dialogue.text = "\n".join(PackedStringArray(visit.get("dialogue", [])))
	row.add_child(dialogue)
	var entry := {
		"node": row, "location": location, "character": character, "label": label,
		"dialogue": dialogue, "remove": remove,
		"id": visit.get("id") if visit.get("id") else "visit_" + Crypto.new().generate_random_bytes(8).hex_encode(),
		"after": visit.get("after_visit") if visit.get("after_visit") else "", "prerequisite": prerequisite,
	}
	_rows.append(entry)
	prerequisite.item_selected.connect(func(index: int) -> void:
		entry["after"] = prerequisite.get_item_metadata(index)
	)
	location.item_selected.connect(func(_index: int) -> void: _refresh_prerequisites())
	character.item_selected.connect(func(_index: int) -> void: _refresh_prerequisites())
	label.focus_exited.connect(_refresh_prerequisites)
	remove.pressed.connect(func() -> void:
		_rows.erase(entry)
		_entries.remove_child(row)
		row.queue_free()
		_refresh_prerequisites()
		set_status("所有对话已移除，应用后删除入口。" if _rows.is_empty() else "")
	)
	if refresh:
		_refresh_prerequisites()
		set_status("")


func _refresh_prerequisites() -> void:
	var options: Dictionary = {}
	for visit in _candidate.get("earlier_visits", []):
		var parts := PackedStringArray([str(visit["scene"])])
		for person in _characters:
			if person["id"] == visit["character_id"]:
				parts.append(str(person["display_name"]))
				break
		for place in _locations:
			if place["id"] == visit["location_id"]:
				parts.append(str(place["name"]))
				break
		if visit["label"] != "":
			parts.append(str(visit["label"]))
		options[visit["id"]] = " · ".join(parts)
	for row in _rows:
		var title: String = row["label"].text.strip_edges()
		var parts := PackedStringArray(["本次", row["character"].get_item_text(row["character"].selected),
			row["location"].get_item_text(row["location"].selected)])
		if not title.is_empty():
			parts.append(title)
		options[row["id"]] = " · ".join(parts)
	for row in _rows:
		var picker: OptionButton = row["prerequisite"]
		picker.clear()
		picker.add_item("进入地图即可交谈")
		picker.set_item_metadata(0, "")
		for id in options:
			if id == row["id"]:
				continue
			picker.add_item("交谈后开启　" + str(options[id]))
			var i := picker.item_count - 1
			picker.set_item_metadata(i, id)
			if id == row["after"]:
				picker.select(i)
		if row["after"] != "" and picker.selected == 0:
			picker.add_item("前置拜访已失效，请重新选择")
			picker.set_item_metadata(picker.item_count - 1, row["after"])
			picker.select(picker.item_count - 1)


func _picker(parent: HBoxContainer, catalog: Array, label_key: String, id: String) -> OptionButton:
	var picker := OptionButton.new()
	picker.clip_text = true
	picker.fit_to_longest_item = false
	picker.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	parent.add_child(picker)
	picker.add_item("选择地点" if label_key == "name" else "选择人物")
	picker.set_item_metadata(0, "")
	for item in catalog:
		picker.add_item(str(item[label_key]))
		var index: int = picker.item_count - 1
		picker.set_item_metadata(index, str(item["id"]))
		if item["id"] == id:
			picker.select(index)
	return picker


func _submit() -> void:
	var visits: Array[Dictionary] = []
	for row in _rows:
		var location: String = str(row["location"].get_selected_metadata())
		var character: String = str(row["character"].get_selected_metadata())
		var lines: PackedStringArray = []
		for line in row["dialogue"].text.split("\n", false):
			if not line.strip_edges().is_empty():
				lines.append(line.strip_edges())
		if location == "" or character == "" or lines.is_empty() or lines.size() > 20:
			set_status("每个事件都需要地点、人物和 1–20 句台词。")
			return
		var visit := {
			"id": row["id"],
			"location_id": location, "character_id": character,
			"label": row["label"].text.strip_edges(), "dialogue": Array(lines),
		}
		if row["after"] != "":
			visit["after_visit"] = row["after"]
		visits.append(visit)
	save_requested.emit({
		"after_segment_id": _candidate["after_segment_id"],
		"anchor_sha256": _candidate["anchor_sha256"],
		"next_paragraph_id": _candidate["next_paragraph_id"],
		"visits": visits,
	})


func set_status(message: String, busy: bool = false) -> void:
	_status.text = message
	_add.disabled = busy or _rows.size() >= MAX_VISITS or _locations.is_empty() or _characters.is_empty()
	_save.disabled = busy or (_rows.is_empty() and _candidate.get("visits", []).is_empty())
	for row in _rows:
		row["location"].disabled = busy
		row["character"].disabled = busy
		row["prerequisite"].disabled = busy
		row["label"].editable = not busy
		row["dialogue"].editable = not busy
		row["remove"].disabled = busy
