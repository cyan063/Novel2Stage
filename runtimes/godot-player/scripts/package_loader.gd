class_name PackageLoader
extends Node
## 故事包运行时虚拟文件系统 PackageVFS（设计文档 6.9.2、6.9.9 节）：
## 兼容外部目录（含以 .storypack 命名的构建目录）与 .storypack/.zip 归档，动态解码贴图与音频。

const ModOverlayScript = preload("res://scripts/core/mod_overlay.gd")

signal loaded(pkg: Dictionary)
signal failed(code: String, message: String)

const ALLOWED_EXTS: Array[String] = [
	".json", ".txt", ".png", ".jpg", ".jpeg", ".webp",
	".ogg", ".mp3", ".wav", ".ttf", ".otf"
]

const EXPRESSION_FALLBACK_CHAIN: Dictionary = {
	"neutral": ["neutral", "calm", "serious"],
	"happy": ["happy", "proud", "surprised", "neutral"],
	"affection": ["affection", "happy", "shy", "neutral"],
	"proud": ["proud", "happy", "serious", "neutral"],
	"sad": ["sad", "bitter", "gloomy", "hurt", "neutral"],
	"bitter": ["bitter", "sad", "gloomy", "awkward", "neutral"],
	"gloomy": ["gloomy", "sad", "bitter", "thinking", "neutral"],
	"hurt": ["hurt", "sad", "afraid", "bitter", "neutral"],
	"angry": ["angry", "serious", "gloomy", "neutral"],
	"serious": ["serious", "thinking", "doubt", "neutral"],
	"thinking": ["thinking", "doubt", "serious", "gloomy", "neutral"],
	"doubt": ["doubt", "thinking", "surprised", "serious", "neutral"],
	"surprised": ["surprised", "afraid", "awkward", "doubt", "neutral"],
	"afraid": ["afraid", "awkward", "hurt", "surprised", "sad", "neutral"],
	"awkward": ["awkward", "afraid", "bitter", "surprised", "sad", "neutral"],
	"shy": ["shy", "awkward", "happy", "neutral"],
}

var extra_mods_dirs: Array = []
var _tex_cache: Dictionary = {}
var _audio_cache: Dictionary = {}


static func is_safe_rel_path(rel_path: String) -> bool:
	if rel_path.is_empty() or rel_path.begins_with("/") or rel_path.find("\\") != -1:
		return false
	if rel_path.find("..") != -1 or rel_path.find(":") != -1:
		return false
	return true


func load_package(path: String) -> Dictionary:
	_tex_cache.clear()
	_audio_cache.clear()
	var norm: String = path.strip_edges()
	if DirAccess.dir_exists_absolute(norm):
		return load_from_dir(norm)
	if FileAccess.file_exists(norm) and (norm.ends_with(".storypack") or norm.ends_with(".zip")):
		return load_from_zip(norm)
	return load_from_dir(norm)


func load_from_dir(dir_path: String) -> Dictionary:
	var manifest_path: String = dir_path.path_join("manifest.json")
	if not FileAccess.file_exists(manifest_path):
		failed.emit("FILE_MISSING", "Missing manifest.json in " + dir_path)
		return {}
	var manifest: Dictionary = _read_json_file(manifest_path)
	if manifest.is_empty():
		failed.emit("JSON_PARSE", "Invalid manifest.json")
		return {}
	var files: Dictionary = manifest.get("files", {})
	var characters_doc: Dictionary = _read_json_file(dir_path.path_join(str(files.get("characters", "story/characters.json"))))
	var locations_doc: Dictionary = _read_json_file(dir_path.path_join(str(files.get("locations", "story/locations.json"))))
	var chapters_doc: Dictionary = _read_json_file(dir_path.path_join(str(files.get("chapters", "story/chapters.json"))))
	var assets_doc: Dictionary = _read_json_file(dir_path.path_join(str(files.get("assets", "story/assets.json"))))

	var scenes_rel: String = str(files.get("scenes", "story/scenes/")).trim_suffix("/")
	var scenes_dir_path: String = dir_path.path_join(scenes_rel)
	var scenes: Dictionary = {}
	var dir: DirAccess = DirAccess.open(scenes_dir_path)
	if dir != null:
		dir.list_dir_begin()
		var fname: String = dir.get_next()
		while fname != "":
			if not dir.current_is_dir() and fname.ends_with(".json"):
				var sc: Dictionary = _read_json_file(scenes_dir_path.path_join(fname))
				if sc.has("id"):
					scenes[str(sc["id"])] = sc
			fname = dir.get_next()
		dir.list_dir_end()

	return _finalize_pkg(
		dir_path, false, manifest,
		characters_doc.get("characters", []),
		locations_doc.get("locations", []),
		chapters_doc.get("chapters", []),
		assets_doc.get("assets", []),
		scenes
	)


func load_from_zip(zip_path: String) -> Dictionary:
	var reader: ZIPReader = ZIPReader.new()
	if reader.open(zip_path) != OK:
		failed.emit("FILE_MISSING", "Cannot open zip archive: " + zip_path)
		return {}
	var manifest_bytes: PackedByteArray = reader.read_file("manifest.json")
	var manifest: Variant = JSON.parse_string(manifest_bytes.get_string_from_utf8())
	if typeof(manifest) != TYPE_DICTIONARY:
		reader.close()
		failed.emit("JSON_PARSE", "Invalid manifest.json in zip")
		return {}
	var files: Dictionary = manifest.get("files", {})
	var scenes_rel: String = str(files.get("scenes", "story/scenes/")).trim_suffix("/") + "/"
	var scenes: Dictionary = {}
	for entry in reader.get_files():
		if not is_safe_rel_path(entry):
			reader.close()
			failed.emit("PATH_UNSAFE", "Unsafe zip entry: " + entry)
			return {}
		if entry.begins_with(scenes_rel) and entry.ends_with(".json"):
			var sc_raw: Variant = JSON.parse_string(reader.read_file(entry).get_string_from_utf8())
			if typeof(sc_raw) == TYPE_DICTIONARY and sc_raw.has("id"):
				scenes[str(sc_raw["id"])] = sc_raw
	var chars_raw: Variant = JSON.parse_string(reader.read_file(str(files.get("characters", "story/characters.json"))).get_string_from_utf8())
	var locs_raw: Variant = JSON.parse_string(reader.read_file(str(files.get("locations", "story/locations.json"))).get_string_from_utf8())
	var chaps_raw: Variant = JSON.parse_string(reader.read_file(str(files.get("chapters", "story/chapters.json"))).get_string_from_utf8())
	var assets_raw: Variant = JSON.parse_string(reader.read_file(str(files.get("assets", "story/assets.json"))).get_string_from_utf8())
	reader.close()

	return _finalize_pkg(
		zip_path, true, manifest,
		chars_raw.get("characters", []) if typeof(chars_raw) == TYPE_DICTIONARY else [],
		locs_raw.get("locations", []) if typeof(locs_raw) == TYPE_DICTIONARY else [],
		chaps_raw.get("chapters", []) if typeof(chaps_raw) == TYPE_DICTIONARY else [],
		assets_raw.get("assets", []) if typeof(assets_raw) == TYPE_DICTIONARY else [],
		scenes
	)


func _finalize_pkg(
	root_path: String, is_zip: bool, manifest: Dictionary,
	chars: Array, locs: Array, chaps: Array, assets: Array, scenes: Dictionary
) -> Dictionary:
	var assets_by_id: Dictionary = {}
	for a in assets:
		if typeof(a) == TYPE_DICTIONARY and a.has("id"):
			assets_by_id[str(a["id"])] = a
	var chars_by_id: Dictionary = {}
	for c in chars:
		if typeof(c) == TYPE_DICTIONARY and c.has("id"):
			chars_by_id[str(c["id"])] = c
	var locs_by_id: Dictionary = {}
	for l in locs:
		if typeof(l) == TYPE_DICTIONARY and l.has("id"):
			locs_by_id[str(l["id"])] = l
	var pkg: Dictionary = {
		"root": root_path,
		"is_zip": is_zip,
		"manifest": manifest,
		"characters": chars,
		"characters_by_id": chars_by_id,
		"locations": locs,
		"locations_by_id": locs_by_id,
		"chapters": chaps,
		"assets": assets,
		"assets_by_id": assets_by_id,
		"scenes": scenes,
	}
	ModOverlayScript.apply_mods_to_package(pkg, extra_mods_dirs)
	loaded.emit(pkg)
	return pkg


func read_package_bytes(pkg: Dictionary, rel_path: String, mods_only: bool = false) -> PackedByteArray:
	if rel_path.begins_with("@mod:"):
		var rest: String = rel_path.trim_prefix("@mod:")
		var slash: int = rest.find("/")
		if slash <= 0:
			return PackedByteArray()
		var mid: String = rest.substr(0, slash)
		var sub_rel: String = rest.substr(slash + 1)
		var by_mid: Dictionary = pkg.get("mod_layers_by_id", {})
		if by_mid.has(mid):
			return ModOverlayScript.read_layer_bytes(by_mid[mid], sub_rel)
		return PackedByteArray()

	if not is_safe_rel_path(rel_path):
		return PackedByteArray()
	for layer in pkg.get("mod_layers_desc", []):
		if typeof(layer) == TYPE_DICTIONARY:
			var mbuf: PackedByteArray = ModOverlayScript.read_layer_bytes(layer, rel_path)
			if not mbuf.is_empty():
				return mbuf
	if mods_only:
		return PackedByteArray()
	var root_path: String = str(pkg.get("root", ""))
	if bool(pkg.get("is_zip", false)):
		var reader: ZIPReader = ZIPReader.new()
		if reader.open(root_path) != OK:
			return PackedByteArray()
		var out: PackedByteArray = reader.read_file(rel_path) if reader.file_exists(rel_path) else PackedByteArray()
		reader.close()
		return out
	var full: String = root_path.path_join(rel_path)
	if not FileAccess.file_exists(full):
		return PackedByteArray()
	return FileAccess.get_file_as_bytes(full)


func load_texture_rel(pkg: Dictionary, rel_path: String) -> Texture2D:
	if rel_path == "":
		return null
	if _tex_cache.has(rel_path):
		return _tex_cache[rel_path]
	var buf: PackedByteArray = read_package_bytes(pkg, rel_path)
	if buf.is_empty():
		return null
	var img: Image = Image.new()
	var ext: String = rel_path.get_extension().to_lower()
	var err: Error = ERR_FILE_UNRECOGNIZED
	if ext == "png":
		err = img.load_png_from_buffer(buf)
	elif ext == "webp":
		err = img.load_webp_from_buffer(buf)
	elif ext == "jpg" or ext == "jpeg":
		err = img.load_jpg_from_buffer(buf)
	if err != OK or img.is_empty():
		return null
	var tex: ImageTexture = ImageTexture.create_from_image(img)
	_tex_cache[rel_path] = tex
	return tex


func load_texture_by_asset_id(pkg: Dictionary, asset_id: String) -> Texture2D:
	var by_id: Dictionary = pkg.get("assets_by_id", {})
	if not by_id.has(asset_id):
		return null
	var entry: Dictionary = by_id[asset_id]
	return load_texture_rel(pkg, str(entry.get("file", "")))


func resolve_portrait_texture(pkg: Dictionary, char_id: String, expr: String, variant: String = "default", exact_variant: bool = false) -> Texture2D:
	var by_id: Dictionary = pkg.get("assets_by_id", {})
	var chars_by_id: Dictionary = pkg.get("characters_by_id", {})
	var c_spec: Dictionary = chars_by_id.get(char_id, {})
	var aid_map: Dictionary = c_spec.get("asset_ids", {}) if typeof(c_spec.get("asset_ids")) == TYPE_DICTIONARY else {}

	var eff_expr: String = expr if expr != "" else str(c_spec.get("default_expression", "neutral"))
	var chain: Array = EXPRESSION_FALLBACK_CHAIN.get(eff_expr, [eff_expr, "neutral"])
	var candidates: Array[String] = []
	if variant != "" and variant != "default":
		for e in chain:
			var es: String = str(e)
			if aid_map.has(variant + "." + es):
				candidates.append(str(aid_map[variant + "." + es]))
			candidates.append("ch.%s.%s.%s" % [char_id, variant, es])
		for k in aid_map.keys():
			if str(k).begins_with(variant + "."):
				candidates.append(str(aid_map[k]))
	for e in chain:
		var es2: String = str(e)
		candidates.append("ch.%s.%s" % [char_id, es2])
		if aid_map.has(es2):
			candidates.append(str(aid_map[es2]))
	for k in aid_map.keys():
		candidates.append(str(aid_map[k]))
	for aid_k in by_id.keys():
		if str(aid_k).begins_with("ch." + char_id + "."):
			candidates.append(str(aid_k))

	for aid in candidates:
		if by_id.has(aid):
			if exact_variant:
				var request: Dictionary = by_id[aid].get("request", {})
				var asset_variant: Variant = request.get("variant")
				var normalized_variant: String = str(asset_variant) if asset_variant != null and str(asset_variant) != "" else "default"
				if normalized_variant != variant:
					continue
				if request.get("character") != char_id:
					# A shared portrait must be bound to the same slot on both character cards.
					var owner: Dictionary = chars_by_id.get(request.get("character"), {})
					var slot := ("" if variant == "default" else variant + ".") + str(request.get("expression", ""))
					if by_id[aid].get("kind") != "portrait" or aid_map.get(slot) != aid or owner.get("asset_ids", {}).get(slot) != aid:
						continue
			var tex: Texture2D = load_texture_by_asset_id(pkg, aid)
			if tex != null:
				var extensions: Variant = by_id[aid].get("extensions")
				if extensions is Dictionary and extensions.get("stage_anchors") is Dictionary:
					tex.set_meta("stage_anchors", extensions["stage_anchors"])
				var native_facing: Variant = extensions.get("portrait_facing") if extensions is Dictionary else null
				tex.set_meta("portrait_facing", "left" if native_facing == "left" else "right")
				return tex
	return null


func resolve_portrait_metrics(pkg: Dictionary, char_id: String, expr: String = "neutral", variant: String = "default") -> Dictionary:
	var by_id: Dictionary = pkg.get("assets_by_id", {})
	var prefix_var: String = "ch.%s.%s." % [char_id, variant] if (variant != "" and variant != "default") else ""
	var probe_ids: Array[String] = []
	if prefix_var != "":
		probe_ids.append(prefix_var + "neutral")
		probe_ids.append(prefix_var + expr)
	probe_ids.append("ch.%s.neutral" % char_id)
	probe_ids.append("ch.%s.%s" % [char_id, expr])
	var links: Dictionary = pkg.get("characters_by_id", {}).get(char_id, {}).get("asset_ids", {})
	for slot in [expr, "neutral"]:
		var key: String = str(slot) if prefix_var == "" else variant + "." + str(slot)
		if links.has(key):
			probe_ids.append(links[key])
	for aid_k in by_id.keys():
		if str(aid_k).begins_with("ch." + char_id + "."):
			probe_ids.append(str(aid_k))
	for aid in probe_ids:
		if by_id.has(aid):
			var entry: Dictionary = by_id[aid] if typeof(by_id[aid]) == TYPE_DICTIONARY else {}
			var ext: Dictionary = entry.get("extensions", {}) if typeof(entry.get("extensions")) == TYPE_DICTIONARY else {}
			var sm: Variant = ext.get("sprite_metrics")
			if typeof(sm) == TYPE_DICTIONARY and not (sm as Dictionary).is_empty():
				return sm as Dictionary
	return {}


func load_audio_by_asset_id(pkg: Dictionary, asset_id: String) -> AudioStream:
	if asset_id == "" or asset_id == "silent":
		return null
	if _audio_cache.has(asset_id):
		return _audio_cache[asset_id]
	var by_id: Dictionary = pkg.get("assets_by_id", {})
	if not by_id.has(asset_id):
		return null
	var asset: Dictionary = by_id[asset_id]
	var rel: String = str(asset.get("file", ""))
	var placeholder_bgm: bool = asset.get("kind") == "bgm" and asset.get("resolver") == "placeholder"
	var buf: PackedByteArray = read_package_bytes(pkg, rel, placeholder_bgm)
	if buf.is_empty():
		return null
	var ext: String = rel.get_extension().to_lower()
	var stream: AudioStream = null
	if ext == "wav":
		stream = AudioStreamWAV.load_from_buffer(buf)
	elif ext == "ogg":
		stream = AudioStreamOggVorbis.load_from_buffer(buf)
	elif ext == "mp3":
		stream = AudioStreamMP3.load_from_buffer(buf)
	if stream != null:
		_audio_cache[asset_id] = stream
	return stream


static func _read_json_file(path: String) -> Dictionary:
	var f: FileAccess = FileAccess.open(path, FileAccess.READ)
	if f == null:
		return {}
	var parsed: Variant = JSON.parse_string(f.get_as_text())
	if typeof(parsed) == TYPE_DICTIONARY:
		return parsed
	return {}


func load_audio_rel(pkg: Dictionary, rel_path: String) -> AudioStream:
	if rel_path == "":
		return null
	if _audio_cache.has(rel_path):
		return _audio_cache[rel_path]
	var buf: PackedByteArray = read_package_bytes(pkg, rel_path)
	if buf.is_empty():
		return null
	var ext: String = rel_path.get_extension().to_lower()
	var stream: AudioStream = null
	if ext == "wav":
		stream = AudioStreamWAV.load_from_buffer(buf)
	elif ext == "ogg":
		stream = AudioStreamOggVorbis.load_from_buffer(buf)
	elif ext == "mp3":
		stream = AudioStreamMP3.load_from_buffer(buf)
	if stream != null:
		_audio_cache[rel_path] = stream
	return stream


func resolve_voice_stream(pkg: Dictionary, scene_id: String, block_id: String) -> AudioStream:
	if block_id == "":
		return null
	var vmap: Dictionary = pkg.get("voice_map", {})
	var k1: String = scene_id + ":" + block_id
	if vmap.has(k1):
		return load_audio_rel(pkg, str(vmap[k1]))
	if vmap.has(block_id):
		return load_audio_rel(pkg, str(vmap[block_id]))
	return null
