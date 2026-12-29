class_name StagePluginAPI
extends RefCounted
## L3 客户端受控插件桥接 API：隔离核心内部节点，向受信插件提供稳定契约。

var _player: Control = null
var _host: Node = null
var _addon_id: String = ""


func _init(player: Control, host: Node, addon_id: String) -> void:
	_player = player
	_host = host
	_addon_id = addon_id


func get_addon_id() -> String:
	return _addon_id


func get_package() -> Dictionary:
	return _player.pkg if _player != null else {}


func get_variables() -> Dictionary:
	return _player.variables if _player != null else {}


func set_variable(key: String, value: Variant) -> void:
	if _player != null and key != "":
		_player.variables[key] = value
		if _host != null:
			_host.notify_variables_changed(_player.variables)


func get_current_scene_id() -> String:
	return _player.curr_scene_id if _player != null else ""


func get_scene_atmosphere() -> Dictionary:
	return _player.stage_canvas.get_atmosphere() if _player != null else {}


func get_visited_scene_ids() -> Array:
	return _player.discovery.visited_scenes.keys() if _player != null else []


func load_asset_texture(asset_id: String) -> Texture2D:
	return _player.loader.load_texture_by_asset_id(_player.pkg, asset_id) if _player != null else null


func get_character_marker(character_id: String, variant: String = "default") -> Dictionary:
	if _player == null or character_id in ["", "char_unknown", "char_crowd"]:
		return {}
	var character: Dictionary = _player.pkg.get("characters_by_id", {}).get(character_id, {})
	if character.is_empty() or bool(character.get("is_narrator", false)):
		return {}
	var reveal: Variant = character.get("first_named_segment_id")
	var met: Dictionary = _player.discovery.met_characters.get(character_id, {})
	if not _player.character_name_visible(character_id) or (reveal is String and reveal != "" and not bool(met.get("named", false))):
		var anonymous: Variant = character.get("default_anonymous_label")
		return {"name": anonymous if anonymous is String and anonymous not in ["", character.get("display_name")] else "未知人物"}
	var texture: Texture2D = _player.loader.resolve_portrait_texture(
		_player.pkg, character_id, "neutral", variant
	)
	return {"name": str(character.get("display_name", character_id)), "texture": texture}
func get_style() -> Script:
	return preload("res://scripts/stage/vn_style.gd")


func get_ui() -> Script:
	return preload("res://scripts/ui/ui_theme.gd")


func register_style_provider(provider_id: String, fn: Callable) -> void:
	UITheme.register_style_provider(_addon_id + ":" + provider_id, fn)


func register_ui_icon(icon_name: String, tex: Texture2D) -> void:
	UITheme.register_icon(icon_name, tex)


func show_ui_toast(msg: String, tone: String = "neutral") -> void:
	if _player != null:
		UIToast.show_on(_player, msg, tone)


func register_hud_button(btn_id: String, label_text: String, on_pressed: Callable) -> Button:
	if _player != null and _player.has_method("register_plugin_hud_button"):
		return _player.register_plugin_hud_button(_addon_id + ":" + btn_id, label_text, on_pressed)
	return null


func mount_overlay(ctrl: Control) -> void:
	if _player != null and ctrl != null and _player.has_method("mount_plugin_overlay"):
		_player.mount_plugin_overlay(ctrl)


func show_toast(msg: String) -> void:
	if _player != null and _player.has_method("_flash_toast"):
		_player._flash_toast(msg)


func play_ui_sfx(kind: String = "ui_click") -> void:
	if _player != null and _player.audio != null:
		UITheme.play_sfx(kind)


func set_voice_provider(provider: Variant) -> void:
	if _host != null:
		_host.voice_provider = provider


func set_portrait_renderer(renderer: Variant) -> void:
	if _host != null:
		_host.portrait_renderer = renderer


func register_settings_section(section_title: String, items: Array) -> void:
	if _player != null and _player.settings_modal != null and _player.settings_modal.has_method("register_plugin_settings"):
		_player.settings_modal.register_plugin_settings(_addon_id, section_title, items)


func set_status_badge(text_str: String) -> void:
	if _player != null and _player.has_method("set_plugin_status_badge"):
		_player.set_plugin_status_badge(text_str)


func spawn_floating_delta(msg: String) -> void:
	if _player != null and _player.has_method("spawn_floating_delta"):
		_player.spawn_floating_delta(msg)
