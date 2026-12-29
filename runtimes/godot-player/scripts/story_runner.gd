class_name StoryRunner
extends Node
## 故事包块解释器、《活侠传》7 槽固定比例布局、Focus() 置顶压暗、微动效、Backlog 与存档恢复状态机（设计文档 6.9.3 节）。

signal trace_emitted(entry: Dictionary)
signal playback_finished()

const Conditions = preload("res://scripts/core/story_conditions.gd")
const Direction = preload("res://scripts/stage/scene_direction.gd")
const ReadingTracks = preload("res://scripts/core/reading_tracks.gd")

var package_data: Dictionary = {}
var effect_manager: EffectManager
var audio_director: AudioDirector
var on_stage: Dictionary = {}
var current_background: String = ""
var current_bgm: String = ""
var current_ambient: String = ""
var current_item: String = ""
var os_mask_active: bool = false
var skip_mode: bool = false
var variables: Dictionary = {}
var jumped_scene_id: String = ""
var backlog: Array[Dictionary] = []
var trace_log: Array[Dictionary] = []
var reading_track := "stage_condensed"

const Presentation = preload("res://scripts/stage/presentation_constants.gd")
const SLOT_POSITIONS_X: Dictionary = Presentation.SLOT_POSITIONS_X
const MOOD_BUBBLES: Dictionary = Presentation.MOOD_BUBBLES
const STRONG_EMOTION_PULSES: Dictionary = Presentation.STRONG_EMOTION_PULSES
const EXPRESSION_FALLBACK_CHAIN: Dictionary = Presentation.EXPRESSION_FALLBACK_CHAIN
const ACTION_TWEENS: Dictionary = Presentation.ACTION_TWEENS


func _init() -> void:
	effect_manager = EffectManager.new()
	audio_director = AudioDirector.new()
	add_child(effect_manager)
	add_child(audio_director)


func set_reduce_effects(enabled: bool) -> void:
	effect_manager.reduce_effects = enabled


func run_package(pkg: Dictionary, start_scene: String = "", autoplay: bool = true) -> Array[Dictionary]:
	package_data = pkg
	audio_director.bind_package(null, pkg)
	trace_log.clear()
	backlog.clear()
	var manifest: Dictionary = pkg.get("manifest", {})
	reading_track = ReadingTracks.normalize(manifest.get("extensions", {}).get("n2s.adaptation_mode"))
	var scenes: Dictionary = pkg.get("scenes", {})
	var curr_scene_id: String = start_scene if start_scene != "" else str(manifest.get("entry_scene", "sc_0001"))

	variables.clear()
	var visited_guard: int = 0
	while curr_scene_id != "" and scenes.has(curr_scene_id) and visited_guard < 10000:
		visited_guard += 1
		jumped_scene_id = ""
		var scene: Dictionary = scenes[curr_scene_id]
		_run_scene(scene, autoplay)
		if jumped_scene_id != "":
			curr_scene_id = jumped_scene_id
			continue
		var next_edges: Array = scene.get("next", [])
		var matched_to: String = ""
		for edge in next_edges:
			if typeof(edge) == TYPE_DICTIONARY and evaluate_condition(edge.get("condition")):
				matched_to = str(edge.get("to", ""))
				break
		if matched_to == "":
			break
		curr_scene_id = matched_to

	_emit_trace({
		"event": "playback_ended",
		"scenes_played": visited_guard,
		"backlog_entries": backlog.size(),
	})
	playback_finished.emit()
	return trace_log


func resume_from_save(pkg: Dictionary, save_data: Dictionary) -> Dictionary:
	package_data = pkg
	var scenes: Dictionary = pkg.get("scenes", {})
	var manifest: Dictionary = pkg.get("manifest", {})
	var sc_id: String = str(save_data.get("scene_id", ""))
	if not scenes.has(sc_id):
		sc_id = str(manifest.get("entry_scene", "sc_0001"))
	var scene: Dictionary = scenes.get(sc_id, {})
	var blk_idx: int = SaveSystem.resolve_block_index(scene, save_data)
	return {"scene_id": sc_id, "block_index": blk_idx}


func _run_scene(scene: Dictionary, _autoplay: bool) -> void:
	var sc_id: String = str(scene.get("id", ""))
	on_stage.clear()
	current_item = ""
	current_ambient = ""
	audio_director.stop_ambient()
	os_mask_active = false
	_emit_trace({
		"event": "scene_start",
		"scene_id": sc_id,
		"title": scene.get("title", ""),
		"timeline": scene.get("timeline", "present"),
		"location_id": scene.get("location_id", null),
		"time_of_day": scene.get("time_of_day", "unknown"),
		"weather": scene.get("weather", "unknown"),
		"location_card": true,
	})
	var blocks: Array = scene.get("blocks", [])
	for block in blocks:
		if typeof(block) != TYPE_DICTIONARY:
			continue
		_execute_block(sc_id, block)
		if jumped_scene_id != "":
			break


func _focus_character(focus_cid: String, new_expr: String = "") -> void:
	## 《活侠传》Focus() 法则：当前焦点角色 Z-Index 置顶(20)、100% 原亮(1.0)、激活头顶 Mood 气泡；
	## 其余在台角色统一 Dimmed (brightness=0.55, z_index=10) 并立即隐藏头顶气泡 (HideMood)。
	for cid in on_stage.keys():
		var st: Dictionary = on_stage[cid]
		if focus_cid != "" and cid == focus_cid:
			if new_expr != "":
				st["expression"] = new_expr
			var curr_expr: String = str(st.get("expression", "neutral"))
			st["focused"] = true
			st["z_index"] = 20
			st["brightness"] = 1.0
			st["mood_bubble"] = MOOD_BUBBLES.get(curr_expr, null)
		else:
			_unfocus(st)


static func _unfocus(member: Dictionary) -> void:
	member.focused = false
	member.z_index = 10
	member.brightness = 0.55
	member.mood_bubble = null


func _apply_action(cid: String, act: String) -> void:
	if cid == "" or act == "" or act == "none" or not on_stage.has(cid):
		return
	on_stage[cid]["last_action"] = act
	if act == "turn_away":
		var curr_facing: String = str(on_stage[cid].get("facing", "right"))
		on_stage[cid]["facing"] = "left" if curr_facing == "right" else "right"
	elif act in ["step_forward", "step_back"]:
		var direction := -1 if on_stage[cid].get("facing") == "left" else 1
		on_stage[cid]["step_offset_x"] = (0.04 if act == "step_forward" else -0.04) * direction


func _execute_block(sc_id: String, block: Dictionary) -> void:
	var btype: String = str(block.get("type", ""))
	var bid: String = str(block.get("id", ""))
	var blk_cond: Variant = block.get("condition", null)
	if blk_cond != null and str(blk_cond).strip_edges() != "" and not evaluate_condition(str(blk_cond)):
		return
	match btype:
		"command":
			var cmd: String = str(block.get("command", ""))
			var trans_dict: Dictionary = block.get("transition", {}) if typeof(block.get("transition", null)) == TYPE_DICTIONARY else {}
			var trans_type: String = str(trans_dict.get("type", ""))
			if cmd == "background":
				var bg_asset := str(block.get("asset", ""))
				if not block.get("extensions", {}).get("n2s.event_cg") or Direction.has_illustration(package_data, bg_asset):
					current_background = bg_asset
			elif cmd == "item_popup":
				var asset := str(block.get("asset", ""))
				if Direction.has_illustration(package_data, asset):
					current_item = asset
			elif cmd == "music":
				var fade: float = 0.6 if block.get("fade") == null else float(block["fade"])
				if block.get("action") == "stop" or block.get("asset") == null:
					audio_director.stop_bgm(fade)
				else:
					audio_director.play_bgm(str(block["asset"]), fade)
				current_bgm = audio_director.current_bgm
			elif cmd == "ambient":
				audio_director.play_ambient("" if block.get("action") == "stop" else str(block.get("asset", "")))
				current_ambient = audio_director.current_ambient
			elif cmd == "sfx":
				audio_director.trigger_sfx(str(block.get("asset", "")))
			elif cmd == "show":
				var cid: String = str(block.get("character", ""))
				var prev_st: Dictionary = on_stage.get(cid, {})
				var expr: String = str(block.expression) if block.get("expression") else str(prev_st.get("expression", "neutral"))
				var pos: String = str(block.position) if block.get("position") else str(prev_st.get("position", "M"))
				var point := Presentation.placement(prev_st, pos, block.get("extensions", {}).get("n2s.position"))
				var keep_from: Variant = block.get("from_position", prev_st.get("from_position", null))
				var keep_trans: String = "slide" if (keep_from != null and (trans_type == "" or trans_type == "fade")) else (trans_type if trans_type != "" else str(prev_st.get("transition", "")))
				var keep_var: Variant = block.get("variant", prev_st.get("variant", null))
				on_stage[cid] = {
					"position": pos,
					"placement": point,
					"slot_x": point.get("x", SLOT_POSITIONS_X.get(pos, 0.50)),
					"step_offset_x": prev_st.get("step_offset_x", 0.0) if pos == prev_st.get("position") and not block.get("extensions", {}).has("n2s.position") else 0.0,
					"from_position": keep_from,
					"facing": block.get("facing", prev_st.get("facing", "right")),
					"expression": expr,
					"variant": keep_var,
					"backstage": bool(block.get("backstage", false)),
					"anonymous": bool(block.get("extensions", {}).get("n2s.anonymous", false)),
					"masked_by_show": bool(block.get("extensions", {}).get("n2s.anonymous", false)),
					"focused": false,
					"z_index": 10,
					"brightness": 0.55,
					"scale": 1.0 - 0.22 * float(point.get("depth", 0)),
					"mood_bubble": MOOD_BUBBLES.get(expr, null),
					"last_action": null,
					"transition": keep_trans,
				}
			elif cmd == "move":
				var m_cid: String = str(block.get("character", ""))
				if on_stage.has(m_cid):
					var member: Dictionary = on_stage[m_cid]
					var to_pos: String = block.to_position if block.get("to_position") else member.position
					var target: Variant = block.get("extensions", {}).get("n2s.position")
					if to_pos != member.position or target != null:
						member.step_offset_x = 0.0
					member.placement = Presentation.placement(member, to_pos, target)
					member.position = to_pos
					member.slot_x = member.placement.get("x", SLOT_POSITIONS_X.get(to_pos, 0.50))
					member.scale = 1.0 - 0.22 * float(member.placement.get("depth", 0))
					if block.get("facing", null) != null:
						on_stage[m_cid]["facing"] = block.get("facing")
					on_stage[m_cid]["mood_bubble"] = null
			elif cmd == "expression":
				var e_cid: String = str(block.get("character", ""))
				var e_val: String = str(block.get("expression", "neutral"))
				if on_stage.has(e_cid):
					on_stage[e_cid]["expression"] = e_val
					on_stage[e_cid]["mood_bubble"] = MOOD_BUBBLES.get(e_val, null)
			elif cmd == "act":
				_apply_action(str(block.get("character", "")), str(block.get("action", "")))
			elif cmd == "hide":
				var h_cid: String = str(block.get("character", ""))
				on_stage.erase(h_cid)
			var subject: String = str(block.get("character", ""))
			if on_stage.has(subject) and not Direction.visible_actor(on_stage, subject):
				_unfocus(on_stage[subject])
			_emit_trace({
				"event": "block",
				"scene_id": sc_id,
				"block_id": bid,
				"type": "command",
				"command": cmd,
				"duration": block.get("duration") if cmd == "wait" else block.get("extensions", {}).get("n2s.stage_pause"),
				"transition": trans_type if trans_type != "" else null,
			})
		"effect":
			var res: Dictionary = effect_manager.apply(block)
			_emit_trace({
				"event": "effect",
				"scene_id": sc_id,
				"block_id": bid,
				"requested": res.get("requested", ""),
				"resolved": res.get("resolved", null),
				"status": res.get("status", "executed"),
			})
		"dialogue", "thought", "narration":
			var raw_spk: Variant = block.get("speaker")
			if raw_spk == null or str(raw_spk) == "":
				raw_spk = block.get("actor")
			var spk: String = "" if raw_spk == null else str(raw_spk)
			var expr: String = "" if block.get("expression") == null else str(block["expression"])
			var act: String = str(block.get("action", ""))
			os_mask_active = (btype == "thought")
			if btype != "narration" and on_stage.has(spk):
				var label: String = str(block.get("display_name_override", ""))
				on_stage[spk]["anonymous"] = on_stage[spk].get("masked_by_show", false) or block.get("extensions", {}).get("n2s.anonymous", false) or "?" in label or "？" in label
			var focus := Direction.focus_character(block, on_stage, spk)
			if focus != spk and on_stage.has(spk) and not expr.is_empty():
				on_stage[spk]["expression"] = expr
			_focus_character(focus, expr if focus == spk else "")
			if spk != "" and on_stage.has(spk) and act != "":
				_apply_action(spk, act)
			for cue in Direction.page_performances([block]):
				if not Direction.visible_actor(on_stage, cue.actor):
					continue
				for step in cue.steps:
					if not step is Dictionary:
						continue
					if step.get("expression") is String:
						on_stage[cue.actor].expression = step.expression
						on_stage[cue.actor].mood_bubble = MOOD_BUBBLES.get(step.expression) if cue.actor == focus else null
					if step.get("action") is String:
						_apply_action(cue.actor, step.action)
			var bubble: Variant = on_stage[focus].get("mood_bubble") if on_stage.has(focus) else null
			backlog.append({
				"scene_id": sc_id,
				"block_id": bid,
				"type": btype,
				"speaker": spk,
				"display_name_override": block.get("display_name_override", null),
				"text": ReadingTracks.text(block, reading_track),
				"verbatim_text": ReadingTracks.text(block, "faithful"),
			})
			_emit_trace({
				"event": "stage_beat" if backlog.back().text == "" else "block",
				"scene_id": sc_id,
				"block_id": bid,
				"type": btype,
				"speaker": spk,
				"focus": focus,
				"visible_characters": on_stage.keys().filter(func(cid): return Direction.visible_actor(on_stage, cid)),
				"mood_bubble": bubble,
				"emotion_pulse": STRONG_EMOTION_PULSES.get(act) if Direction.visible_actor(on_stage, spk) else null,
				"os_mask": os_mask_active,
				"item": current_item if current_item != "" else null,
				"scenic_breath": (btype == "narration" and spk == "" and str(block.get("layout", "default")) != "center"),
			})
			current_item = ""
		"set":
			var var_name: String = str(block.get("variable", ""))
			var op_str: String = str(block.get("op", "="))
			var val: Variant = block.get("value", 0)
			if var_name != "":
				if op_str == "+=" and (typeof(val) == TYPE_INT or typeof(val) == TYPE_FLOAT):
					variables[var_name] = float(variables.get(var_name, 0)) + float(val)
				elif op_str == "-=" and (typeof(val) == TYPE_INT or typeof(val) == TYPE_FLOAT):
					variables[var_name] = float(variables.get(var_name, 0)) - float(val)
				else:
					variables[var_name] = val
			_emit_trace({
				"event": "set",
				"scene_id": sc_id,
				"block_id": bid,
				"variable": var_name,
				"op": op_str,
				"value": val,
			})
		"choice":
			var opts: Array = block.get("options", [])
			if not opts.is_empty():
				var pre_choice_snap: Dictionary = on_stage.duplicate(true)
				var chosen: Dictionary = opts[0]
				for opt in opts:
					if typeof(opt) == TYPE_DICTIONARY and evaluate_condition(opt.get("condition")):
						chosen = opt
						break
				var chosen_id: String = str(chosen.get("id", ""))
				if chosen_id != "":
					variables[chosen_id] = true
				var flags_arr: Variant = chosen.get("flags", [])
				if typeof(flags_arr) == TYPE_ARRAY:
					for flg in flags_arr:
						if str(flg) != "":
							variables[str(flg)] = true
				var set_dict: Variant = chosen.get("set", null)
				if typeof(set_dict) == TYPE_DICTIONARY:
					apply_set_dict(set_dict)
				_emit_trace({
					"event": "choice",
					"scene_id": sc_id,
					"block_id": bid,
					"selected_option": str(chosen.get("id", "opt_01")),
					"lineage": str(chosen.get("lineage", "derived")),
					"to": chosen.get("to", null),
				})
				var inline_blocks: Array = chosen.get("blocks", [])
				for ib in inline_blocks:
					if typeof(ib) == TYPE_DICTIONARY:
						_execute_block(sc_id, ib)
				var to_sc: Variant = chosen.get("to", null)
				if to_sc != null and str(to_sc) != "":
					jumped_scene_id = str(to_sc)
				elif not inline_blocks.is_empty():
					on_stage = pre_choice_snap
					_emit_trace({
						"event": "choice_gather",
						"scene_id": sc_id,
						"block_id": bid,
						"stage_restored": true,
					})
		_:
			_emit_trace({
				"event": "skipped_unknown_block",
				"scene_id": sc_id,
				"block_id": bid,
				"type": btype,
			})


func _emit_trace(entry: Dictionary) -> void:
	trace_log.append(entry)
	trace_emitted.emit(entry)


func evaluate_condition(expr: Variant) -> bool:
	return Conditions.evaluate(expr, variables)


func apply_set_dict(set_map: Dictionary) -> void:
	for raw_key in set_map.keys():
		var k: String = str(raw_key)
		var val: Variant = set_map[raw_key]
		if k.ends_with("+"):
			var vn: String = k.substr(0, k.length() - 1)
			variables[vn] = float(variables.get(vn, 0)) + float(val)
		elif k.ends_with("-"):
			var vn2: String = k.substr(0, k.length() - 1)
			variables[vn2] = float(variables.get(vn2, 0)) - float(val)
		else:
			variables[k] = val
