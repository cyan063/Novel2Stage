class_name PluginHost
extends Node
## 客户端三级插件宿主（设计文档 6.9.10 节）：管理 ThemePack、FXPack 与 L3 Addon 受控总线。

const ThemeRegistryScript = preload("res://scripts/core/theme_registry.gd")
const StagePluginAPIScript = preload("res://scripts/core/stage_plugin_api.gd")
const UIThemeScript = preload("res://scripts/ui/ui_theme.gd")
const ADDON_PREFS_PATH: String = "user://addon_prefs.json"
const HeadBubbleScript = preload("res://scripts/stage/head_bubble.gd")

const SAFE_ASSET_EXTS: Array[String] = [
	".png", ".jpg", ".jpeg", ".webp", ".ttf", ".otf", ".ogg", ".wav", ".mp3"
]

var themes_by_id: Dictionary = {}
var fx_packs_list: Array[Dictionary] = []
var transition_masks: Dictionary = {}
var particle_presets: Dictionary = {}
var addon_manifests: Array[Dictionary] = []
var loaded_addons: Array[String] = []
var active_addon_instances: Dictionary = {}
var disabled_addons: Dictionary = {}

var portrait_renderer: Variant = null
var voice_provider: Variant = null
var _bound_player: Control = null


static func resolve_default_plugins_dir() -> String:
	var exe_dir: String = OS.get_executable_path().get_base_dir()
	var adj: String = exe_dir.path_join("plugins")
	if DirAccess.dir_exists_absolute(adj):
		return adj
	var repo_cand: String = ProjectSettings.globalize_path("res://").path_join("../../plugins").simplify_path()
	if DirAccess.dir_exists_absolute(repo_cand):
		return repo_cand
	return adj


static func is_safe_asset_rel(rel: String) -> bool:
	if rel == "" or rel.begins_with("/") or rel.find("\\") != -1 or rel.find("..") != -1 or rel.find(":") != -1:
		return false
	var ext: String = "." + rel.get_extension().to_lower()
	return SAFE_ASSET_EXTS.has(ext)


func _load_addon_prefs() -> void:
	disabled_addons.clear()
	if not FileAccess.file_exists(ADDON_PREFS_PATH):
		return
	var d: Dictionary = _read_json(ADDON_PREFS_PATH)
	if typeof(d.get("disabled")) == TYPE_DICTIONARY:
		disabled_addons = (d["disabled"] as Dictionary).duplicate(true)


func set_addon_enabled(addon_id: String, enabled: bool) -> void:
	if enabled:
		disabled_addons.erase(addon_id)
	else:
		disabled_addons[addon_id] = true
	var fa: FileAccess = FileAccess.open(ADDON_PREFS_PATH, FileAccess.WRITE)
	if fa != null:
		fa.store_string(JSON.stringify({"disabled": disabled_addons}, "\t"))
		fa.close()
	if _bound_player != null:
		bind_stage_player(_bound_player)


func scan_local_plugins(plugins_dir: String = "") -> void:
	_load_addon_prefs()
	themes_by_id.clear()
	fx_packs_list.clear()
	transition_masks.clear()
	particle_presets.clear()
	addon_manifests.clear()
	loaded_addons.clear()

	var builtin: Dictionary = ThemeRegistryScript.default_theme_spec()
	themes_by_id[str(builtin["id"])] = builtin
	_scan_theme_dir(UIThemeScript.BUILTIN_THEME_DIR, true)
	fx_packs_list.append({
		"id": EffectManager.PACK_ID, "name": EffectManager.PACK_NAME,
		"description": "内置 %d 种特效，可在「演出」中为片段插入特效。" % EffectManager.CATALOG.size(),
	})
	var cloud_moods: Dictionary = HeadBubbleScript.builtin_pack()
	if not cloud_moods.is_empty():
		fx_packs_list.append(cloud_moods)

	var root_dir: String = plugins_dir if plugins_dir != "" else resolve_default_plugins_dir()
	if not DirAccess.dir_exists_absolute(root_dir):
		return

	# L1: 声明式皮肤包 plugins/themes/*/theme.json（同 id 覆盖内置主题）
	_scan_theme_dir(root_dir.path_join("themes"), false)
	UIThemeScript.register_theme_library(themes_by_id)

	# L2: 灰度转场遮罩与粒子预设 plugins/fx/*/fx.json
	var fx_root: String = root_dir.path_join("fx")
	var d_fx: DirAccess = DirAccess.open(fx_root)
	if d_fx != null:
		d_fx.list_dir_begin()
		var sub2: String = d_fx.get_next()
		while sub2 != "":
			if d_fx.current_is_dir() and not sub2.begins_with("."):
				var fx_spec: Dictionary = _read_json(fx_root.path_join(sub2).path_join("fx.json"))
				if fx_spec.get("id") in [EffectManager.PACK_ID, cloud_moods.get("id")]:
					sub2 = d_fx.get_next()
					continue
				if fx_spec.has("id"):
					fx_packs_list.append(fx_spec)
				var masks: Variant = fx_spec.get("transition_masks", {})
				if typeof(masks) == TYPE_DICTIONARY and _validate_asset_dict(masks):
					for mk in masks.keys():
						transition_masks[str(mk)] = fx_root.path_join(sub2).path_join(str(masks[mk]))
				var parts: Variant = fx_spec.get("particle_presets", {})
				if typeof(parts) == TYPE_DICTIONARY:
					for pk in parts.keys():
						particle_presets[str(pk)] = parts[pk]
			sub2 = d_fx.get_next()
		d_fx.list_dir_end()

	# L3: 扫描本地受信 plugins/addons/<id>/addon.json 与 .pck
	_scan_addons_dir(root_dir.path_join("addons"))


func adopt_bundled_particle_presets(manifest_extensions: Dictionary) -> void:
	## 故事包随带的粒子预设只作兜底：本机已安装的特效包同名时以本机为准；
	## 只接受对象形式的预设，其余字段忽略（前向兼容）。
	var plan: Variant = manifest_extensions.get("asset_plan", {})
	if typeof(plan) != TYPE_DICTIONARY:
		return
	var bundled: Variant = (plan as Dictionary).get("particle_presets", {})
	if typeof(bundled) != TYPE_DICTIONARY:
		return
	for key in (bundled as Dictionary).keys():
		if particle_presets.has(str(key)):
			continue
		if typeof(bundled[key]) == TYPE_DICTIONARY:
			particle_presets[str(key)] = bundled[key]


func _scan_theme_dir(th_root: String, builtin: bool) -> void:
	var d_th: DirAccess = DirAccess.open(th_root)
	if d_th == null:
		return
	d_th.list_dir_begin()
	var sub: String = d_th.get_next()
	while sub != "":
		if d_th.current_is_dir() and not sub.begins_with("."):
			var mf: String = th_root.path_join(sub).path_join("theme.json")
			var spec: Dictionary = _read_json(mf)
			if spec.has("id") and _validate_theme_spec(spec):
				spec["dir"] = th_root.path_join(sub)
				spec["builtin"] = builtin
				themes_by_id[str(spec["id"])] = spec
		sub = d_th.get_next()
	d_th.list_dir_end()


func _validate_theme_spec(spec: Dictionary) -> bool:
	for section in ["assets", "icons", "fonts"]:
		var table: Variant = spec.get(section, {})
		if typeof(table) != TYPE_DICTIONARY:
			continue
		for key in (table as Dictionary).keys():
			var rel: String = str(table[key])
			if rel == "" or (section == "fonts" and rel.begins_with("builtin:")):
				continue
			if not is_safe_asset_rel(rel):
				push_warning("theme '%s' rejected: unsafe %s.%s = %s" % [str(spec.get("id", "?")), section, key, rel])
				return false
	return true


func _scan_addons_dir(ad_root: String) -> void:
	var d_ad: DirAccess = DirAccess.open(ad_root)
	if d_ad == null:
		return
	d_ad.list_dir_begin()
	var item: String = d_ad.get_next()
	while item != "":
		if not item.begins_with("."):
			var full_p: String = ad_root.path_join(item)
			if d_ad.current_is_dir():
				var mf: Dictionary = _read_json(full_p.path_join("addon.json"))
				if mf.has("id") and mf.has("entry"):
					var entry_rel: String = str(mf["entry"])
					if entry_rel.find("..") == -1 and FileAccess.file_exists(full_p.path_join(entry_rel)):
						mf["dir"] = full_p
						mf["entry_path"] = full_p.path_join(entry_rel)
						mf["enabled"] = not disabled_addons.has(str(mf["id"]))
						addon_manifests.append(mf)
						loaded_addons.append(str(mf["id"]))
			elif item.ends_with(".pck"):
				if ProjectSettings.load_resource_pack(full_p, false):
					var stem: String = item.get_basename()
					loaded_addons.append(stem)
					var res_mf: Dictionary = _read_json("res://addons/%s/addon.json" % stem)
					if res_mf.has("id") and res_mf.has("entry"):
						res_mf["entry_path"] = "res://addons/%s/%s" % [stem, str(res_mf["entry"])]
						res_mf["enabled"] = not disabled_addons.has(str(res_mf["id"]))
						addon_manifests.append(res_mf)
		item = d_ad.get_next()
	d_ad.list_dir_end()


func bind_stage_player(player: Control) -> void:
	_bound_player = player
	if _bound_player != null and _bound_player.has_method("clear_plugin_mounts"):
		_bound_player.clear_plugin_mounts()
	for k in active_addon_instances.keys():
		var old_inst: Variant = active_addon_instances[k]
		if old_inst is Node and is_instance_valid(old_inst):
			(old_inst as Node).queue_free()
	active_addon_instances.clear()
	portrait_renderer = null
	voice_provider = null

	if _bound_player == null:
		return

	for mf in addon_manifests:
		var aid: String = str(mf.get("id", ""))
		var is_en: bool = not disabled_addons.has(aid)
		mf["enabled"] = is_en
		if not is_en:
			continue
		var ep: String = str(mf.get("entry_path", ""))
		var inst: Object = _instantiate_addon_script(ep)
		if inst == null:
			continue
		if inst is Node:
			add_child(inst as Node)
		active_addon_instances[aid] = inst
		if inst.has_method("register"):
			var api: RefCounted = StagePluginAPIScript.new(_bound_player, self, aid)
			inst.call("register", api)


static func _instantiate_addon_script(script_path: String) -> Object:
	if script_path.begins_with("res://"):
		var res_scr: Variant = load(script_path)
		if res_scr is Script:
			return (res_scr as Script).new()
		return null
	if not FileAccess.file_exists(script_path):
		return null
	var src: String = FileAccess.get_file_as_string(script_path)
	if src.strip_edges() == "":
		return null
	var gd: GDScript = GDScript.new()
	gd.source_code = src
	if gd.reload() != OK:
		push_error("Failed to compile addon script: " + script_path)
		return null
	return gd.new()


func notify_package_started(pkg: Dictionary) -> void:
	for aid in active_addon_instances.keys():
		var inst: Object = active_addon_instances[aid]
		if inst != null and inst.has_method("on_package_started"):
			inst.call("on_package_started", pkg)


func notify_scene_entered(scene_id: String, scene_dict: Dictionary) -> void:
	for aid in active_addon_instances.keys():
		var inst: Object = active_addon_instances[aid]
		if inst != null and inst.has_method("on_scene_entered"):
			inst.call("on_scene_entered", scene_id, scene_dict)


func notify_block_presented(block_dict: Dictionary, speaker_id: String) -> void:
	for aid in active_addon_instances.keys():
		var inst: Object = active_addon_instances[aid]
		if inst != null and inst.has_method("on_block_presented"):
			inst.call("on_block_presented", block_dict, speaker_id)


func notify_choice_selected(opt_dict: Dictionary) -> void:
	for aid in active_addon_instances.keys():
		var inst: Object = active_addon_instances[aid]
		if inst != null and inst.has_method("on_choice_selected"):
			inst.call("on_choice_selected", opt_dict)


func build_choice_view(presentation: String, config: Dictionary, options: Array, choose: Callable) -> Control:
	for inst in active_addon_instances.values():
		if inst != null and inst.has_method("build_choice_view"):
			var view: Variant = inst.call(
				"build_choice_view", presentation, config.duplicate(true), options.duplicate(true), choose
			)
			if view is Control and view.get_parent() == null:
				return view
	return null


func notify_variables_changed(vars_dict: Dictionary) -> void:
	for aid in active_addon_instances.keys():
		var inst: Object = active_addon_instances[aid]
		if inst != null and inst.has_method("on_variables_changed"):
			inst.call("on_variables_changed", vars_dict)


func capture_addons_save() -> Dictionary:
	var out: Dictionary = {}
	for aid in active_addon_instances.keys():
		var inst: Object = active_addon_instances[aid]
		if inst != null and inst.has_method("on_save_capture"):
			var st: Variant = inst.call("on_save_capture")
			if typeof(st) == TYPE_DICTIONARY:
				out[str(aid)] = st
	return out


func restore_addons_save(saved_map: Dictionary) -> void:
	for aid in active_addon_instances.keys():
		var inst: Object = active_addon_instances[aid]
		if inst != null and inst.has_method("on_save_restore") and saved_map.has(str(aid)):
			var st: Variant = saved_map[str(aid)]
			if typeof(st) == TYPE_DICTIONARY:
				inst.call("on_save_restore", st)


static func _validate_asset_dict(mapping: Variant) -> bool:
	if typeof(mapping) != TYPE_DICTIONARY:
		return false
	for k in mapping.keys():
		if not is_safe_asset_rel(str(mapping[k])):
			return false
	return true


static func _read_json(path: String) -> Dictionary:
	if not FileAccess.file_exists(path):
		return {}
	var fa: FileAccess = FileAccess.open(path, FileAccess.READ)
	if fa == null:
		return {}
	var parsed: Variant = JSON.parse_string(fa.get_as_text())
	return parsed if typeof(parsed) == TYPE_DICTIONARY else {}
