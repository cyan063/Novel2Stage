class_name ModOverlay
extends RefCounted
## L2.5 玩家侧零代码运行时 Mod 虚拟文件系统叠层引擎（资产替换 + 外挂语音轨 + 增量支线合并）。

const FORBIDDEN_MOD_EXTS: Array[String] = [
	".gd", ".gdc", ".pck", ".exe", ".dll", ".so", ".dylib", ".py", ".bat", ".cmd", ".sh", ".ps1"
]
const VOICE_EXTS: Array[String] = [".wav", ".ogg", ".mp3"]


static func is_safe_mod_entry(rel_path: String) -> bool:
	if rel_path == "" or rel_path.begins_with("/") or rel_path.find("\\") != -1:
		return false
	if rel_path.find("..") != -1 or rel_path.find(":") != -1:
		return false
	var ext: String = "." + rel_path.get_extension().to_lower()
	return not FORBIDDEN_MOD_EXTS.has(ext)


static func _prefs_path(package_id: String) -> String:
	var safe_id: String = (package_id if package_id != "" else "default").validate_filename()
	var dir_p: String = "user://saves/" + safe_id
	DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(dir_p))
	return dir_p + "/mod_prefs.json"


static func load_mod_prefs(package_id: String) -> Dictionary:
	var p: String = _prefs_path(package_id)
	if not FileAccess.file_exists(p):
		return {"disabled": {}, "order": []}
	var fa: FileAccess = FileAccess.open(p, FileAccess.READ)
	if fa == null:
		return {"disabled": {}, "order": []}
	var d: Variant = JSON.parse_string(fa.get_as_text())
	fa.close()
	if typeof(d) == TYPE_DICTIONARY:
		return {
			"disabled": d.get("disabled", {}) if typeof(d.get("disabled")) == TYPE_DICTIONARY else {},
			"order": d.get("order", []) if typeof(d.get("order")) == TYPE_ARRAY else [],
		}
	return {"disabled": {}, "order": []}


static func save_mod_prefs(package_id: String, prefs: Dictionary) -> void:
	var fa: FileAccess = FileAccess.open(_prefs_path(package_id), FileAccess.WRITE)
	if fa != null:
		fa.store_string(JSON.stringify(prefs, "\t"))
		fa.close()


static func candidate_mods_roots(pkg_root: String, extra_dirs: Array = []) -> Array[String]:
	var roots: Array[String] = []
	for ed in extra_dirs:
		var s: String = str(ed).strip_edges()
		if s != "" and not roots.has(s):
			roots.append(s)
	if pkg_root != "":
		var base_dir: String = pkg_root.get_base_dir() if FileAccess.file_exists(pkg_root) else pkg_root
		var adj1: String = base_dir.path_join("mods")
		var adj2: String = base_dir.get_base_dir().path_join("mods")
		if not roots.has(adj1):
			roots.append(adj1)
		if not roots.has(adj2):
			roots.append(adj2)
	var exe_mods: String = OS.get_executable_path().get_base_dir().path_join("mods")
	if not roots.has(exe_mods):
		roots.append(exe_mods)
	var repo_mods: String = ProjectSettings.globalize_path("res://").path_join("../../mods").simplify_path()
	if not roots.has(repo_mods):
		roots.append(repo_mods)
	return roots


static func discover_mods_for_package(pkg: Dictionary, extra_dirs: Array = []) -> Array[Dictionary]:
	var manifest: Dictionary = pkg.get("manifest", {})
	var pkg_id: String = str(manifest.get("package_id", ""))
	var pkg_title: String = str(manifest.get("title", ""))
	var prefs: Dictionary = load_mod_prefs(pkg_id)
	var disabled_map: Dictionary = prefs["disabled"]
	var order_arr: Array = prefs["order"]

	var found_by_id: Dictionary = {}
	for mroot in candidate_mods_roots(str(pkg.get("root", "")), extra_dirs):
		if not DirAccess.dir_exists_absolute(mroot):
			continue
		var d: DirAccess = DirAccess.open(mroot)
		if d == null:
			continue
		d.list_dir_begin()
		var entry: String = d.get_next()
		while entry != "":
			if not entry.begins_with("."):
				var full_p: String = mroot.path_join(entry)
				var info: Dictionary = {}
				if d.current_is_dir():
					info = _inspect_dir_mod(full_p)
				elif entry.to_lower().ends_with(".zip") or entry.to_lower().ends_with(".modpack"):
					info = _inspect_zip_mod(full_p)
				if not info.is_empty():
					var target_p: String = str(info.get("target_package_id", "*"))
					var match_ok: bool = (
						target_p in ["", "*"]
						or target_p == pkg_id
						or (pkg_title != "" and target_p == pkg_title)
					)
					if match_ok and not found_by_id.has(str(info["id"])):
						var mid: String = str(info["id"])
						info["enabled"] = not bool(disabled_map.get(mid, false))
						found_by_id[mid] = info
			entry = d.get_next()
		d.list_dir_end()

	var list: Array[Dictionary] = []
	for k in found_by_id.keys():
		list.append(found_by_id[k])

	list.sort_custom(func(a: Dictionary, b: Dictionary) -> bool:
		var ia: int = order_arr.find(str(a["id"]))
		var ib: int = order_arr.find(str(b["id"]))
		if ia != -1 and ib != -1:
			return ia < ib
		var pa: int = int(a.get("priority", 100))
		var pb: int = int(b.get("priority", 100))
		if pa != pb:
			return pa < pb
		return str(a["id"]) < str(b["id"])
	)
	return list


static func _inspect_dir_mod(dir_path: String) -> Dictionary:
	var mf: String = dir_path.path_join("mod.json")
	if not FileAccess.file_exists(mf):
		return {}
	var fa: FileAccess = FileAccess.open(mf, FileAccess.READ)
	if fa == null:
		return {}
	var raw: Variant = JSON.parse_string(fa.get_as_text())
	fa.close()
	if typeof(raw) != TYPE_DICTIONARY or not raw.has("id"):
		return {}
	var out: Dictionary = (raw as Dictionary).duplicate(true)
	out["path"] = dir_path
	out["is_zip"] = false
	out["valid"] = true
	return out


static func _inspect_zip_mod(zip_path: String) -> Dictionary:
	var zr: ZIPReader = ZIPReader.new()
	if zr.open(zip_path) != OK:
		return {}
	if not zr.file_exists("mod.json"):
		zr.close()
		return {}
	for f in zr.get_files():
		if not f.ends_with("/") and not is_safe_mod_entry(f):
			zr.close()
			return {}
	var raw: Variant = JSON.parse_string(zr.read_file("mod.json").get_string_from_utf8())
	zr.close()
	if typeof(raw) != TYPE_DICTIONARY or not raw.has("id"):
		return {}
	var out: Dictionary = (raw as Dictionary).duplicate(true)
	out["path"] = zip_path
	out["is_zip"] = true
	out["valid"] = true
	return out


static func read_layer_bytes(layer: Dictionary, rel_path: String) -> PackedByteArray:
	if not is_safe_mod_entry(rel_path):
		return PackedByteArray()
	var lpath: String = str(layer.get("path", ""))
	if bool(layer.get("is_zip", false)):
		var zr: ZIPReader = ZIPReader.new()
		if zr.open(lpath) != OK:
			return PackedByteArray()
		var buf: PackedByteArray = zr.read_file(rel_path) if zr.file_exists(rel_path) else PackedByteArray()
		zr.close()
		return buf
	var full: String = lpath.path_join(rel_path)
	if not FileAccess.file_exists(full):
		return PackedByteArray()
	return FileAccess.get_file_as_bytes(full)


static func _read_layer_json(layer: Dictionary, rel_path: String) -> Variant:
	var buf: PackedByteArray = read_layer_bytes(layer, rel_path)
	if buf.is_empty():
		return null
	return JSON.parse_string(buf.get_string_from_utf8())


static func apply_mods_to_package(pkg: Dictionary, extra_dirs: Array = []) -> void:
	var mods: Array[Dictionary] = discover_mods_for_package(pkg, extra_dirs)
	pkg["discovered_mods"] = mods
	var active_layers: Array[Dictionary] = []
	var layers_by_id: Dictionary = {}
	var voice_map: Dictionary = {}

	# 按优先级从低到高依次叠加，高优先级覆盖低优先级
	for m in mods:
		if not bool(m.get("enabled", true)) or not bool(m.get("valid", true)):
			continue
		var mid: String = str(m["id"])
		active_layers.append(m)
		layers_by_id[mid] = m
		_merge_assets_patch(pkg, m, mid)
		_merge_voice_entries(m, mid, voice_map)
		_merge_mod_scenes(pkg, m)
		_apply_scene_patches(pkg, m)

	# 读取同名相对路径时从最高优先级反向查找
	var rev_layers: Array[Dictionary] = active_layers.duplicate()
	rev_layers.reverse()
	pkg["mod_layers_desc"] = rev_layers
	pkg["mod_layers_by_id"] = layers_by_id
	pkg["voice_map"] = voice_map


static func _merge_assets_patch(pkg: Dictionary, layer: Dictionary, mid: String) -> void:
	var patch: Variant = _read_layer_json(layer, "assets_patch.json")
	if typeof(patch) != TYPE_DICTIONARY:
		return
	var assets_by_id: Dictionary = pkg.get("assets_by_id", {})
	var items: Variant = patch.get("assets", {})
	if typeof(items) == TYPE_DICTIONARY:
		for aid in items.keys():
			var rel: String = str(items[aid])
			if is_safe_mod_entry(rel):
				assets_by_id[str(aid)] = {"id": str(aid), "file": "@mod:" + mid + "/" + rel}
	elif typeof(items) == TYPE_ARRAY:
		for entry in items:
			if typeof(entry) == TYPE_DICTIONARY and entry.has("id") and entry.has("file"):
				var rel2: String = str(entry["file"])
				if is_safe_mod_entry(rel2):
					var dup: Dictionary = (entry as Dictionary).duplicate(true)
					dup["file"] = "@mod:" + mid + "/" + rel2
					assets_by_id[str(entry["id"])] = dup


static func _merge_voice_entries(layer: Dictionary, mid: String, voice_map: Dictionary) -> void:
	var explicit_vm: Variant = _read_layer_json(layer, "voice_map.json")
	if typeof(explicit_vm) == TYPE_DICTIONARY:
		for k in explicit_vm.keys():
			var rel: String = str(explicit_vm[k])
			if is_safe_mod_entry(rel):
				voice_map[str(k)] = "@mod:" + mid + "/" + rel

	# 自动扫描约定目录 voices/<scene_id>/<block_id>.(wav|ogg|mp3)
	if bool(layer.get("is_zip", false)):
		var zr: ZIPReader = ZIPReader.new()
		if zr.open(str(layer.get("path", ""))) == OK:
			for f in zr.get_files():
				if f.begins_with("voices/") and is_safe_mod_entry(f):
					_register_voice_rel(f, mid, voice_map)
			zr.close()
	else:
		var vroot: String = str(layer.get("path", "")).path_join("voices")
		if DirAccess.dir_exists_absolute(vroot):
			var d1: DirAccess = DirAccess.open(vroot)
			if d1 != null:
				d1.list_dir_begin()
				var sub: String = d1.get_next()
				while sub != "":
					if d1.current_is_dir() and not sub.begins_with("."):
						var d2: DirAccess = DirAccess.open(vroot.path_join(sub))
						if d2 != null:
							d2.list_dir_begin()
							var vf: String = d2.get_next()
							while vf != "":
								if not d2.current_is_dir():
									_register_voice_rel("voices/" + sub + "/" + vf, mid, voice_map)
								vf = d2.get_next()
							d2.list_dir_end()
					elif not d1.current_is_dir():
						_register_voice_rel("voices/" + sub, mid, voice_map)
					sub = d1.get_next()
				d1.list_dir_end()


static func _register_voice_rel(rel: String, mid: String, voice_map: Dictionary) -> void:
	var ext: String = "." + rel.get_extension().to_lower()
	if not VOICE_EXTS.has(ext):
		return
	var parts: PackedStringArray = rel.split("/")
	if parts.size() == 3:
		var sc_id: String = parts[1]
		var blk_id: String = parts[2].get_basename()
		voice_map[sc_id + ":" + blk_id] = "@mod:" + mid + "/" + rel
		voice_map[blk_id] = "@mod:" + mid + "/" + rel
	elif parts.size() == 2:
		var blk_only: String = parts[1].get_basename()
		voice_map[blk_only] = "@mod:" + mid + "/" + rel


static func _merge_mod_scenes(pkg: Dictionary, layer: Dictionary) -> void:
	var scenes: Dictionary = pkg.get("scenes", {})
	if bool(layer.get("is_zip", false)):
		var zr: ZIPReader = ZIPReader.new()
		if zr.open(str(layer.get("path", ""))) == OK:
			for f in zr.get_files():
				if f.begins_with("scenes/") and f.ends_with(".json") and is_safe_mod_entry(f):
					var sc: Variant = JSON.parse_string(zr.read_file(f).get_string_from_utf8())
					if typeof(sc) == TYPE_DICTIONARY and sc.has("id"):
						scenes[str(sc["id"])] = sc
			zr.close()
	else:
		var sroot: String = str(layer.get("path", "")).path_join("scenes")
		if DirAccess.dir_exists_absolute(sroot):
			var d: DirAccess = DirAccess.open(sroot)
			if d != null:
				d.list_dir_begin()
				var fn: String = d.get_next()
				while fn != "":
					if not d.current_is_dir() and fn.ends_with(".json"):
						var raw_b: PackedByteArray = FileAccess.get_file_as_bytes(sroot.path_join(fn))
						var sc2: Variant = JSON.parse_string(raw_b.get_string_from_utf8())
						if typeof(sc2) == TYPE_DICTIONARY and sc2.has("id"):
							scenes[str(sc2["id"])] = sc2
					fn = d.get_next()
				d.list_dir_end()


static func _apply_scene_patches(pkg: Dictionary, layer: Dictionary) -> void:
	var doc: Variant = _read_layer_json(layer, "scene_patches.json")
	if typeof(doc) != TYPE_DICTIONARY:
		return
	var scenes: Dictionary = pkg.get("scenes", {})
	for p in doc.get("patches", []):
		if typeof(p) != TYPE_DICTIONARY:
			continue
		var op: String = str(p.get("op", ""))
		var sc_id: String = str(p.get("scene_id", ""))
		if not scenes.has(sc_id):
			continue
		var blocks: Array = scenes[sc_id].get("blocks", [])
		if op == "inject_choice_option":
			var target_cid: String = str(p.get("choice_block_id", ""))
			var opt_dict: Variant = p.get("option")
			if typeof(opt_dict) != TYPE_DICTIONARY:
				continue
			for blk in blocks:
				if typeof(blk) == TYPE_DICTIONARY and str(blk.get("type", "")) == "choice":
					if target_cid == "" or str(blk.get("id", "")) == target_cid:
						var opts: Array = blk.get("options", [])
						opts.append((opt_dict as Dictionary).duplicate(true))
						blk["options"] = opts
						break
		elif op == "insert_blocks_after":
			var after_id: String = str(p.get("after_block_id", ""))
			var new_blks: Variant = p.get("blocks", [])
			if typeof(new_blks) != TYPE_ARRAY:
				continue
			for i in range(blocks.size()):
				if typeof(blocks[i]) == TYPE_DICTIONARY and str(blocks[i].get("id", "")) == after_id:
					for j in range((new_blks as Array).size()):
						var block: Dictionary = (new_blks[j] as Dictionary).duplicate(true)
						blocks.insert(i + 1 + j, block)
						if block.get("type") == "choice":
							scenes[sc_id]["type"] = "branching"
					break
