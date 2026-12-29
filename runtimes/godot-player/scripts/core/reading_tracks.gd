extends RefCounted

const MODES: Array[String] = ["stage_condensed", "faithful", "stage_brief"]
const LABELS: Array[String] = ["舞台凝练", "逐字原著", "舞台精简"]


static func normalize(mode: Variant) -> String:
	if mode == "verbatim":
		return "faithful"
	return mode if mode is String and mode in MODES else "stage_condensed"


static func brief(block: Dictionary) -> Dictionary:
	var ext: Variant = block.get("extensions")
	if block.get("type") != "narration" or not ext is Dictionary:
		return {}
	var data: Variant = ext.get("n2s.brief")
	if not data is Dictionary or not data.get("text") is String or ext.get("n2s.verbatim_text") != block.get("text"):
		return {}
	return data


static func text(block: Dictionary, mode: String) -> String:
	var base := str(block.get("text", ""))
	var ext: Variant = block.get("extensions")
	if not ext is Dictionary:
		return base
	if mode == "faithful":
		var lead: Variant = ext.get("n2s.verbatim_lead")
		var body: Variant = ext.get("n2s.verbatim_text")
		var tail: Variant = ext.get("n2s.verbatim_tail")
		return (lead if lead is String else "") + (body if body is String else base) + (tail if tail is String else "")
	if mode == "stage_brief":
		var info := brief(block)
		if not info.is_empty():
			return info.text
	if block.get("type") == "narration" and ext.get("n2s.condensed_text") is String:
		return ext["n2s.condensed_text"]
	return base


static func selector() -> OptionButton:
	var options := OptionButton.new()
	for label in LABELS:
		options.add_item(label)
	options.tooltip_text = "凝练保留叙述，精简只折叠已演出的旁白，长段保留必要原句。离线或证据不足时保留正文。播放中按 V 切换。"
	return options
