class_name DiscoveryTracker
extends RefCounted
## 作品级跨周目探索进度、防剧透人物揭示状态与流程图秒级回跳检查点持久化。

var package_id: String = "default"
var visited_scenes: Dictionary = {}
var read_blocks: Dictionary = {}
var chosen_options: Dictionary = {}
var met_characters: Dictionary = {}
var unlocked_cgs: Dictionary = {}
var unlocked_items: Dictionary = {}
var checkpoints: Dictionary = {}
var _read_dirty_count: int = 0


static func _base_dir(pkg_id: String) -> String:
	var safe_id: String = (pkg_id if pkg_id != "" else "default").validate_filename()
	var dir_p: String = "user://saves/" + safe_id
	DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(dir_p))
	return dir_p


func load_for_package(pkg_id: String) -> void:
	package_id = pkg_id if pkg_id != "" else "default"
	visited_scenes.clear()
	read_blocks.clear()
	chosen_options.clear()
	met_characters.clear()
	unlocked_cgs.clear()
	unlocked_items.clear()
	checkpoints.clear()
	_read_dirty_count = 0
	var path: String = _base_dir(package_id) + "/discovery.json"
	if not FileAccess.file_exists(path):
		return
	var fa: FileAccess = FileAccess.open(path, FileAccess.READ)
	if fa == null:
		return
	var d: Variant = JSON.parse_string(fa.get_as_text())
	fa.close()
	if typeof(d) != TYPE_DICTIONARY:
		return
	if typeof(d.get("visited_scenes")) == TYPE_DICTIONARY:
		visited_scenes = (d["visited_scenes"] as Dictionary).duplicate(true)
	if typeof(d.get("read_blocks")) == TYPE_DICTIONARY:
		read_blocks = (d["read_blocks"] as Dictionary).duplicate(true)
	if typeof(d.get("chosen_options")) == TYPE_DICTIONARY:
		chosen_options = (d["chosen_options"] as Dictionary).duplicate(true)
	if typeof(d.get("met_characters")) == TYPE_DICTIONARY:
		met_characters = (d["met_characters"] as Dictionary).duplicate(true)
	if typeof(d.get("unlocked_cgs")) == TYPE_DICTIONARY:
		unlocked_cgs = (d["unlocked_cgs"] as Dictionary).duplicate(true)
	if typeof(d.get("unlocked_items")) == TYPE_DICTIONARY:
		unlocked_items = (d["unlocked_items"] as Dictionary).duplicate(true)
	if typeof(d.get("checkpoints")) == TYPE_DICTIONARY:
		checkpoints = (d["checkpoints"] as Dictionary).duplicate(true)


func save_to_disk() -> void:
	var path: String = _base_dir(package_id) + "/discovery.json"
	var fa: FileAccess = FileAccess.open(path, FileAccess.WRITE)
	if fa == null:
		return
	_read_dirty_count = 0
	var payload: Dictionary = {
		"version": 1,
		"package_id": package_id,
		"visited_scenes": visited_scenes,
		"read_blocks": read_blocks,
		"chosen_options": chosen_options,
		"met_characters": met_characters,
		"unlocked_cgs": unlocked_cgs,
		"unlocked_items": unlocked_items,
		"checkpoints": checkpoints,
	}
	fa.store_string(JSON.stringify(payload, "\t"))
	fa.close()


func mark_scene_visited(scene_id: String) -> void:
	if scene_id == "":
		return
	var changed: bool = not visited_scenes.has(scene_id)
	visited_scenes[scene_id] = true
	if changed:
		save_to_disk()


func mark_option_chosen(option_id: String) -> void:
	if option_id == "":
		return
	var changed: bool = not chosen_options.has(option_id)
	chosen_options[option_id] = true
	if changed:
		save_to_disk()


func record_character(
	char_id: String, revealed_name: bool, scene_id: String,
	variant: String = "default", expr: String = "neutral"
) -> void:
	if char_id == "" or char_id in ["char_unknown", "char_crowd"]:
		return
	var prev: Dictionary = met_characters.get(char_id, {
		"named": false,
		"first_scene": scene_id,
		"variants": [],
		"expressions": [],
	})
	var dirty: bool = not met_characters.has(char_id)
	if revealed_name and not bool(prev.get("named", false)):
		prev["named"] = true
		dirty = true
	if str(prev.get("first_scene", "")) == "" and scene_id != "":
		prev["first_scene"] = scene_id
		dirty = true
	var vars_arr: Array = prev.get("variants", []) if typeof(prev.get("variants")) == TYPE_ARRAY else []
	var v_clean: String = variant if variant != "" else "default"
	if revealed_name and not vars_arr.has(v_clean):
		vars_arr.append(v_clean)
		prev["variants"] = vars_arr
		dirty = true
	var expr_arr: Array = prev.get("expressions", []) if typeof(prev.get("expressions")) == TYPE_ARRAY else []
	var e_clean: String = expr if expr != "" else "neutral"
	if revealed_name and not expr_arr.has(e_clean):
		expr_arr.append(e_clean)
		prev["expressions"] = expr_arr
		dirty = true
	met_characters[char_id] = prev
	if dirty:
		save_to_disk()


func record_cg(cg_id: String, asset_id: String, title: String, scene_id: String) -> void:
	var key: String = asset_id if asset_id != "" else cg_id
	if key == "":
		return
	var changed: bool = not unlocked_cgs.has(key)
	unlocked_cgs[key] = {
		"cg_id": cg_id,
		"asset_id": asset_id,
		"title": title,
		"scene_id": scene_id,
	}
	if changed:
		save_to_disk()


func record_item(item_id: String, asset_id: String, label: String, scene_id: String) -> void:
	var key: String = asset_id if asset_id != "" else item_id
	if key == "":
		return
	var changed: bool = not unlocked_items.has(key)
	unlocked_items[key] = {
		"item_id": item_id,
		"asset_id": asset_id,
		"label": label,
		"scene_id": scene_id,
	}
	if changed:
		save_to_disk()


func save_checkpoint(cp_key: String, scene_id: String, queue_idx: int, stage_snap: Dictionary, vars_snap: Dictionary) -> void:
	if cp_key == "" or scene_id == "":
		return
	checkpoints[cp_key] = {
		"scene_id": scene_id,
		"queue_idx": queue_idx,
		"stage_snapshot": stage_snap.duplicate(true),
		"variables": vars_snap.duplicate(true),
	}
	save_to_disk()


func get_checkpoint(cp_key: String) -> Dictionary:
	var v: Variant = checkpoints.get(cp_key, {})
	return v if typeof(v) == TYPE_DICTIONARY else {}


static func make_block_key(scene_id: String, blk: Dictionary, blk_idx: int) -> String:
	var bid: String = str(blk.get("id", ""))
	if bid != "":
		return "%s:%s" % [scene_id, bid]
	var txt: String = str(blk.get("text", ""))
	return "%s:#%d:%x" % [scene_id, blk_idx, txt.hash()]


func is_block_read(block_key: String) -> bool:
	if block_key == "":
		return false
	return bool(read_blocks.get(block_key, false))


func mark_block_read(block_key: String, flush_now: bool = false) -> void:
	if block_key == "":
		return
	if not read_blocks.has(block_key):
		read_blocks[block_key] = true
		_read_dirty_count += 1
		if flush_now or _read_dirty_count >= 4:
			save_to_disk()
	elif flush_now and _read_dirty_count > 0:
		save_to_disk()
