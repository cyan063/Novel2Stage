extends RefCounted

const ReadingTracks = preload("res://scripts/core/reading_tracks.gd")

static func cue(block: Dictionary) -> Dictionary:
	var extensions: Variant = block.get("extensions")
	var value: Variant = extensions.get("n2s.direction") if extensions is Dictionary else null
	return value if value is Dictionary else {}


static func has_illustration(pkg: Dictionary, asset_id: String) -> bool:
	var row: Dictionary = pkg.get("assets_by_id", {}).get(asset_id, {})
	return row.get("file") is String and not row.file.is_empty() and row.get("resolver") != "placeholder"


static func focus_character(block: Dictionary, cast: Dictionary, fallback: String) -> String:
	var requested: Variant = cue(block).get("focus")
	if requested is String and visible_actor(cast, requested) and not cast[requested].get("anonymous", false):
		return requested
	return fallback if visible_actor(cast, fallback) else ""


static func _phrase_end(line: String, perf: Dictionary) -> int:
	var phrase: Variant = perf.get("after_text")
	if not phrase is String or phrase.is_empty():
		return -1
	var selection: Variant = perf.get("occurrence")
	var start := line.find(phrase)
	if selection == null:
		if start >= 0 and line.find(phrase, start + 1) >= 0:
			return -1
	else:
		if typeof(selection) not in [TYPE_INT, TYPE_FLOAT] or selection < 1 or selection != floor(selection):
			return -1
		var seen := 1
		while start >= 0 and seen < selection:
			start = line.find(phrase, start + 1)
			seen += 1
	return start + phrase.length() if start >= 0 else -1


static func page_performances(page: Array, mode := "stage_condensed") -> Array[Dictionary]:
	var cues: Array[Dictionary] = []
	var offset := 0
	for block in page:
		var line := str(block.get("text", ""))
		var shown := ReadingTracks.text(block, mode)
		var items: Variant = cue(block).get("performances", [])
		if items is Array:
			for item in items:
				if not item is Dictionary or not item.get("actor") is String or not item.get("steps") is Array:
					continue
				var end := _phrase_end(line, item)
				if end < 0:
					push_warning("句内演出需要重绑 %s「%s」" % [block.get("id", ""), item.get("after_text", "")])
					continue
				if line != shown:
					var lead := str(block.get("extensions", {}).get("n2s.verbatim_lead", ""))
					end = lead.length() + end if shown.substr(lead.length(), line.length()) == line else shown.length()
				cues.append({"end": offset + end, "order": cues.size(), "actor": item.actor, "steps": item.steps})
		offset += shown.length()
	cues.sort_custom(func(a, b): return a.order < b.order if a.end == b.end else a.end < b.end)
	return cues


static func visible_actor(cast: Dictionary, cid: String) -> bool:
	var member: Dictionary = cast.get(cid, {})
	return (
		not member.is_empty() and not member.get("backstage", false)
		and member.get("position") not in ["SL", "SR", "offscreen_left", "offscreen_right"]
	)


# The text cursor starts chains. Once started, their holds advance on the scene clock.
var cues: Array[Dictionary] = []
var cursor := 0
var running: Dictionary = {}
var density := "standard"
var recent := {}
var page_number := 0


func allow_detail(key: String, important: bool = false) -> bool:
	if density == "rich":
		return true
	if density == "restrained" and not important:
		return false
	var interval := 4 if density == "restrained" else 2
	if page_number - int(recent.get(key, -interval)) < interval:
		return false
	recent[key] = page_number
	return true


func allow_gesture(actor: String, action: String) -> bool:
	return action not in ["nod", "shake_head", "tremble", "jump"] or allow_detail("act:" + actor, action == "tremble")


func open_page(page: Array, mode := "stage_condensed") -> void:
	cues = page_performances(page, mode)
	cursor = 0
	running.clear()


func reveal(shown: int, apply: Callable, silent: bool = false) -> void:
	while cursor < cues.size() and cues[cursor].end <= shown:
		var item := cues[cursor]
		cursor += 1
		var actor: String = item.actor
		if running.has(actor):
			_advance(actor, INF, apply, true)
		running[actor] = {"steps": item.steps, "index": 0, "remaining": 0.0}
		_advance(actor, INF if silent else 0.0, apply, silent)


func tick(ms: float, apply: Callable) -> void:
	for actor in running.keys():
		_advance(actor, ms, apply, false)


func settle(apply: Callable) -> void:
	for actor in running.keys():
		_advance(actor, INF, apply, true)
	reveal(2147483647, apply, true)


func _advance(actor: String, elapsed: float, apply: Callable, silent: bool) -> void:
	var chain: Dictionary = running[actor]
	chain.remaining -= elapsed
	while chain.remaining <= 0:
		if chain.index >= chain.steps.size():
			running.erase(actor)
			return
		var step: Variant = chain.steps[chain.index]
		chain.index += 1
		if step is Dictionary:
			apply.call(actor, step, silent)
			chain.remaining += maxf(0.0, float(step.get("hold_ms", 0)))
