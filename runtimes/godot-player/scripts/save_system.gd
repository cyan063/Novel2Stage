class_name SaveSystem
extends Node
## 多槽位图文存档、自动存档、缩略图持久化与按块 ID 容错恢复系统。

const MANUAL_SLOT_COUNT: int = 8


static func build_save_payload(
	package_id: String,
	scene_id: String,
	block_id: String,
	block_index_hint: int,
	stage_snapshot: Dictionary
) -> Dictionary:
	var dt: Dictionary = Time.get_datetime_dict_from_system(false)
	var disp_time: String = "%04d-%02d-%02d %02d:%02d:%02d" % [
		int(dt.get("year", 2026)), int(dt.get("month", 1)), int(dt.get("day", 1)),
		int(dt.get("hour", 0)), int(dt.get("minute", 0)), int(dt.get("second", 0))
	]
	return {
		"save_version": 2,
		"package_id": package_id,
		"scene_id": scene_id,
		"block_id": block_id,
		"block_index_hint": block_index_hint,
		"stage_snapshot": stage_snapshot,
		"variables": {},
		"scene_title": "",
		"excerpt": "",
		"backlog": [],
		"unix_time": int(Time.get_unix_time_from_system()),
		"timestamp": disp_time,
	}


static func resolve_block_index(scene: Dictionary, save_data: Dictionary) -> int:
	var blocks: Array = scene.get("blocks", [])
	var target_id: String = str(save_data.get("block_id", ""))
	for i in range(blocks.size()):
		var b: Dictionary = blocks[i]
		if str(b.get("id", "")) == target_id:
			return i + int(resume_after(b, save_data))
	var hint: int = int(save_data.get("block_index_hint", 0))
	if hint >= 0 and hint < blocks.size():
		return hint
	return 0


static func resume_after(block: Dictionary, data: Dictionary) -> bool:
	return data.get("after_command") == true and block.get("type") in ["command", "effect"] and not str(data.get("block_id", "")).is_empty() and block.get("id") == data.block_id


static func save_dir_for_package(package_id: String) -> String:
	var safe_id: String = (package_id if package_id != "" else "default").validate_filename()
	var dir_p: String = "user://saves/" + safe_id
	DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(dir_p))
	return dir_p


static func all_slot_defs() -> Array[Dictionary]:
	var defs: Array[Dictionary] = [
		{"id": "autosave", "label": "AUTO · 自动记录", "readonly_manual": true},
		{"id": "quicksave", "label": "QUICK · 快速存档 (F5)", "readonly_manual": false},
	]
	for i in range(1, MANUAL_SLOT_COUNT + 1):
		defs.append({
			"id": "slot_%02d" % i,
			"label": "NO.%02d · 记忆书签" % i,
			"readonly_manual": false,
		})
	return defs


static func write_slot(package_id: String, slot_id: String, payload: Dictionary, thumb: Image = null) -> bool:
	var base: String = save_dir_for_package(package_id)
	var json_p: String = base + "/" + slot_id + ".json"
	var fa: FileAccess = FileAccess.open(json_p, FileAccess.WRITE)
	if fa == null:
		return false
	fa.store_string(JSON.stringify(payload, "\t"))
	fa.close()
	if thumb != null and not thumb.is_empty():
		var copy_img: Image = thumb.duplicate() as Image
		copy_img.resize(320, 180, Image.INTERPOLATE_BILINEAR)
		copy_img.save_png(ProjectSettings.globalize_path(base + "/" + slot_id + ".png"))
	return true


static func read_slot(package_id: String, slot_id: String) -> Dictionary:
	var json_p: String = save_dir_for_package(package_id) + "/" + slot_id + ".json"
	if not FileAccess.file_exists(json_p):
		return {}
	var fa: FileAccess = FileAccess.open(json_p, FileAccess.READ)
	if fa == null:
		return {}
	var parsed: Variant = JSON.parse_string(fa.get_as_text())
	fa.close()
	return parsed if typeof(parsed) == TYPE_DICTIONARY else {}


static func load_slot_thumbnail(package_id: String, slot_id: String) -> Texture2D:
	var png_p: String = ProjectSettings.globalize_path(save_dir_for_package(package_id) + "/" + slot_id + ".png")
	if not FileAccess.file_exists(png_p):
		return null
	var img: Image = Image.load_from_file(png_p)
	if img == null or img.is_empty():
		return null
	return ImageTexture.create_from_image(img)


static func find_latest_save(package_id: String) -> Dictionary:
	var best: Dictionary = {}
	var best_ts: int = -1
	for d in all_slot_defs():
		var sid: String = str(d["id"])
		var data: Dictionary = read_slot(package_id, sid)
		if data.is_empty():
			continue
		var ts: int = int(data.get("unix_time", 0))
		if best.is_empty() or ts >= best_ts:
			best = data
			best["slot_id"] = sid
			best["slot_label"] = str(d["label"])
			best_ts = ts
	return best
