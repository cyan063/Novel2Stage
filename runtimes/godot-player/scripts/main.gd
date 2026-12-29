extends Node
## Novel2Stage 双态桌面客户端入口（设计文档 6.9.1、6.9.9 节）。

const PackageLoaderScript = preload("res://scripts/package_loader.gd")
const StoryRunnerScript = preload("res://scripts/story_runner.gd")
const PluginHostScript = preload("res://scripts/core/plugin_host.gd")
const ThemeRegistryScript = preload("res://scripts/core/theme_registry.gd")
const StudioViewScript = preload("res://scripts/studio/studio_view.gd")
const HomeViewScript = preload("res://scripts/home/home_view.gd")
const InteractivePlayerScript = preload("res://scripts/stage/interactive_player.gd")
const UIGalleryScript = preload("res://scripts/ui/ui_gallery.gd")
const ThemePreviewCardScript = preload("res://scripts/ui/ui_theme_preview.gd")

var plugin_host: Node
var studio_layer: CanvasLayer
var studio_view: Control
var _studio_audio: AudioDirector
var home_layer: CanvasLayer
var home_view: Control
var player_layer: CanvasLayer
var interactive_player: Control
var _global_return_to: String = "home"
var _saved_studio_scale: float = 1.0
var _stage_return_to: String = "workshop"
var _opening_workshop: bool = false
var _closing := false
var _home_project_cards: Array = []

@onready var legacy_stage: Node2D = $Stage
@onready var legacy_ui: CanvasLayer = $UI


func _notification(what: int) -> void:
	if what == NOTIFICATION_PREDELETE:
		UITheme.shutdown()


func _request_quit(code: int = 0) -> void:
	if _closing:
		return
	_closing = true
	var tree := get_tree()
	if DisplayServer.get_name() != "headless":
		var playing := false
		for channel in find_children("*", "AudioStreamPlayer", true, false):
			if channel.playing:
				channel.stop()
				playing = true
		if playing:
			tree.paused = true
			# shortcut: 给混音线程 64 ms 实时清理，若慢驱动仍残留则改为按混音周期同步。
			var deadline := Time.get_ticks_msec() + 64
			while Time.get_ticks_msec() < deadline:
				await tree.process_frame
	tree.quit(code)


func _ready() -> void:
	get_tree().auto_accept_quit = false
	get_window().close_requested.connect(_request_quit)
	var parsed: Dictionary = _parse_args()
	var launcher_file: String = parsed["launcher_file"]
	if launcher_file != "":
		if _quit_if_launcher_closed(launcher_file):
			return
		var timer := Timer.new()
		timer.process_mode = Node.PROCESS_MODE_ALWAYS
		timer.ignore_time_scale = true
		add_child(timer)
		timer.timeout.connect(_quit_if_launcher_closed.bind(launcher_file))
		timer.start(0.25)

	legacy_stage.visible = false
	legacy_ui.visible = false
	UITheme.load_audio_prefs()
	UITheme.load_font_prefs()
	get_tree().node_added.connect(_bind_click_sound)

	plugin_host = PluginHostScript.new()
	add_child(plugin_host)
	plugin_host.scan_local_plugins()

	var pkg_path: String = str(parsed["package"])
	var start_scene: String = str(parsed["scene"])
	var autoplay: bool = bool(parsed["autoplay"])
	var trace_path: String = str(parsed["trace"])
	var studio_url: String = str(parsed["studio_url"])
	var studio_token: String = str(parsed["studio_token"])
	var smoke_test: bool = bool(parsed["smoke_test"])
	var shot_mode: String = str(parsed["shot_mode"])

	if shot_mode == "theme_preview":
		await _run_theme_preview(str(parsed["theme_id"]), str(parsed["screenshot"]))
		return

	if shot_mode == "ui_gallery":
		await _run_ui_gallery(str(parsed["theme_id"]), str(parsed["screenshot"]))
		return

	if pkg_path == "" and studio_url == "" and not smoke_test:
		pkg_path = _detect_bundled_storypack()

	if pkg_path != "":
		if autoplay or trace_path != "":
			await _run_headless_trace(pkg_path, start_scene, trace_path)
		else:
			var is_test_i: bool = bool(parsed["test_interactive"])
			var skip_t: bool = is_test_i and (shot_mode == "" or shot_mode in ["stage", "save", "backlog", "flowchart", "codex", "bond", "mods", "settings", "center", "choice"])
			var ok_open: bool = _open_interactive_stage(pkg_path, start_scene, false, skip_t)
			if is_test_i:
				await _run_interactive_probe(ok_open, str(parsed["screenshot"]), shot_mode, int(parsed["steps"]))
		return

	await _enter_studio_mode(studio_url, studio_token, smoke_test)


func _quit_if_launcher_closed(path: String) -> bool:
	if FileAccess.file_exists(path):
		return false
	print_verbose("Novel2Stage launcher requested shutdown.")
	_request_quit()
	return true


func _bind_click_sound(node: Node) -> void:
	var director: AudioDirector = _studio_audio
	if player_layer != null and player_layer.is_ancestor_of(node):
		director = interactive_player.audio
	if director == null:
		return
	# Keep the clicked control's audio even if pressing it switches between Studio and the stage.
	var activation: Signal
	var sound: Callable = director.play_ui_sfx.bind("ui_click")
	if node is BaseButton:
		activation = node.pressed
	elif node is PopupMenu:
		activation = node.index_pressed
		sound = sound.unbind(1)
	elif node is ItemList:
		activation = node.item_selected
		sound = sound.unbind(1)
	elif node is TabBar:
		activation = node.tab_clicked
		sound = sound.unbind(1)
	else:
		return
	if not activation.is_connected(sound):
		activation.connect(sound)


func _sync_studio_audio_theme() -> void:
	if player_layer == null or not player_layer.visible:
		var spec: Dictionary = plugin_host.themes_by_id.get(UITheme.theme_id, {})
		_studio_audio.apply_theme_sfx(spec)


func _run_theme_preview(theme_id: String, shot_path: String) -> void:
	var spec: Dictionary = ThemeRegistryScript.default_theme_spec()
	if theme_id != "" and plugin_host.themes_by_id.has(theme_id):
		spec = plugin_host.themes_by_id[theme_id]
	UITheme.apply(spec)
	var layer: CanvasLayer = CanvasLayer.new()
	add_child(layer)
	var card: Control = ThemePreviewCardScript.new()
	layer.add_child(card)
	await get_tree().create_timer(0.4).timeout
	await RenderingServer.frame_post_draw
	if shot_path != "" and DisplayServer.get_name() != "headless":
		var img: Image = get_viewport().get_texture().get_image()
		if img != null:
			img.resize(960, 540, Image.INTERPOLATE_LANCZOS)
			img.save_png(shot_path)
	print("THEME_PREVIEW_OK theme=%s" % UITheme.theme_id)
	get_tree().quit(0)


func _run_ui_gallery(theme_id: String, shot_path: String) -> void:
	var spec: Dictionary = ThemeRegistryScript.default_theme_spec()
	if theme_id != "" and plugin_host.themes_by_id.has(theme_id):
		spec = plugin_host.themes_by_id[theme_id]
	elif theme_id != "":
		push_warning("ui_gallery: theme '%s' not found, using default" % theme_id)
	UITheme.apply(spec)
	var layer: CanvasLayer = CanvasLayer.new()
	add_child(layer)
	var gallery: Control = UIGalleryScript.new()
	layer.add_child(gallery)
	await get_tree().create_timer(0.5).timeout
	await RenderingServer.frame_post_draw
	if shot_path != "" and DisplayServer.get_name() != "headless":
		var img: Image = get_viewport().get_texture().get_image()
		if img != null:
			img.save_png(shot_path)
	print("UI_GALLERY_OK theme=%s warnings=%d" % [UITheme.theme_id, UITheme.warnings.size()])
	for w in UITheme.warnings:
		print("UI_GALLERY_WARN ", w)
	get_tree().quit(0)


func _run_interactive_probe(ok_open: bool, shot_path: String, shot_mode: String, steps: int) -> void:
	await get_tree().process_frame
	if shot_mode == "title":
		interactive_player._from_studio = true
		interactive_player.set_host_return_target("home")
		interactive_player._open_title_screen()
		await get_tree().create_timer(0.35).timeout
	elif shot_mode == "eyecatch":
		interactive_player.settings_modal.prefs["title_cards"] = "scene"
		interactive_player._start_fresh_from_title()
		await get_tree().create_timer(0.50).timeout
	else:
		for _step in range(steps):
			interactive_player.step_forward()
		if shot_mode == "stage":
			interactive_player.set_host_return_target("home")
			interactive_player.step_backward()
		await get_tree().create_timer(0.35).timeout
		if shot_mode == "choice":
			interactive_player._load_scene("sc_0003", 0, false)
			for _i in range(60):
				if interactive_player.choice_panel.visible:
					break
				interactive_player.step_forward()
				await get_tree().process_frame
			await get_tree().create_timer(0.55).timeout
		elif shot_mode == "save":
			await RenderingServer.frame_post_draw
			interactive_player.save_to_slot("slot_01")
			interactive_player._open_save_gallery()
			await get_tree().create_timer(0.20).timeout
		elif shot_mode == "backlog":
			interactive_player._toggle_backlog()
			await get_tree().create_timer(0.20).timeout
		elif shot_mode == "flowchart":
			interactive_player.discovery.mark_scene_visited("sc_0001")
			interactive_player.discovery.mark_scene_visited("sc_0002")
			interactive_player.discovery.mark_scene_visited("sc_0003")
			interactive_player.discovery.mark_option_chosen("opt_if_show_shard")
			interactive_player._open_flowchart()
			await get_tree().create_timer(0.25).timeout
		elif shot_mode == "codex":
			interactive_player.discovery.record_character("char_shen", false, "sc_0001", "default", "neutral")
			interactive_player._open_codex()
			await get_tree().create_timer(0.25).timeout
		elif shot_mode == "bond":
			interactive_player.variables["trust"] = 2
			plugin_host.notify_variables_changed(interactive_player.variables)
			if plugin_host.active_addon_instances.has("bond_tracker"):
				plugin_host.active_addon_instances["bond_tracker"].call("_toggle_modal")
			await get_tree().create_timer(0.25).timeout
		elif shot_mode == "mods":
			interactive_player._open_mod_manager()
			await get_tree().create_timer(0.25).timeout
		elif shot_mode == "settings":
			interactive_player._from_studio = true
			interactive_player.set_host_return_target("home")
			interactive_player._open_settings()
			await get_tree().create_timer(0.45).timeout
			if shot_path != "" and DisplayServer.get_name() != "headless":
				await RenderingServer.frame_post_draw
				var img_d: Image = get_viewport().get_texture().get_image()
				if img_d != null:
					img_d.save_png(shot_path.get_basename() + "_display.png")
			interactive_player.settings_modal._switch_page(1)
			await get_tree().create_timer(0.65).timeout
		elif shot_mode == "center":
			interactive_player._present_text_block({
				"id": "b_climax_demo",
				"type": "narration",
				"layout": "center",
				"text": "那一夜，北境最后一座烽台熄灭了。\n此后百年，山河无恙。无人知晓守夜人的姓名。",
			}, 0)
			await get_tree().create_timer(UITheme.dur("slow") + 0.1).timeout

	var map_art := interactive_player.choice_panel.find_child("MapArt", true, false) as Control
	var has_bg: bool = interactive_player.stage_canvas.bg_front.texture != null \
		or interactive_player.title_overlay.visible or (map_art != null and map_art.is_visible_in_tree())
	if shot_path != "" and DisplayServer.get_name() != "headless":
		await RenderingServer.frame_post_draw
		var img: Image = get_viewport().get_texture().get_image()
		if img != null:
			img.save_png(shot_path)
	print("INTERACTIVE_OK open=%s bg=%s chars=%d mode=%s line=%s" % [
		str(ok_open), str(has_bg), interactive_player.stage_canvas.slots_by_char.size(),
		shot_mode if shot_mode != "" else "stage", interactive_player.plain_body_text.substr(0, 16)
	])
	_request_quit(0 if (ok_open and has_bg) else 1)


static func _parse_args() -> Dictionary:
	var args: PackedStringArray = OS.get_cmdline_user_args()
	if args.is_empty():
		args = OS.get_cmdline_args()
	var out: Dictionary = {
		"package": "", "scene": "", "autoplay": false, "trace": "",
		"studio_url": "", "studio_token": "", "smoke_test": false, "launcher_file": "",
		"test_interactive": false, "screenshot": "", "shot_mode": "", "steps": 8, "repro_project": "", "studio_shots": "", "theme_id": "",
		"no_home": false, "home_shot": "", "settings_shot": "", "workshop_shot": "", "workshop_project": "", "workshop_roundtrip": false, "assets_roundtrip": "", "assets_shot": "", "library_roundtrip": "", "library_shot": "", "library_src": "", "packs_roundtrip": "", "packs_shot": "",
	}
	var i: int = 0
	while i < args.size():
		var a: String = args[i]
		if a == "--package" and i + 1 < args.size():
			out["package"] = args[i + 1]; i += 2
		elif a == "--scene" and i + 1 < args.size():
			out["scene"] = args[i + 1]; i += 2
		elif a == "--trace" and i + 1 < args.size():
			out["trace"] = args[i + 1]; i += 2
		elif a == "--launcher-file" and i + 1 < args.size():
			out["launcher_file"] = args[i + 1]; i += 2
		elif a == "--studio-url" and i + 1 < args.size():
			out["studio_url"] = args[i + 1]; i += 2
		elif a == "--studio-token" and i + 1 < args.size():
			out["studio_token"] = args[i + 1]; i += 2
		elif a == "--autoplay":
			out["autoplay"] = true; i += 1
		elif a == "--smoke-test":
			out["smoke_test"] = true; i += 1
		elif a == "--test-interactive":
			out["test_interactive"] = true; i += 1
		elif a == "--screenshot" and i + 1 < args.size():
			out["screenshot"] = args[i + 1]; i += 2
		elif a == "--shot-mode" and i + 1 < args.size():
			out["shot_mode"] = args[i + 1]; i += 2
		elif a == "--steps" and i + 1 < args.size():
			out["steps"] = int(args[i + 1]); i += 2
		elif a == "--repro-project" and i + 1 < args.size():
			out["repro_project"] = args[i + 1]; i += 2
		elif a == "--studio-shots" and i + 1 < args.size():
			out["studio_shots"] = args[i + 1]; i += 2
		elif a == "--no-home":
			out["no_home"] = true; i += 1
		elif a == "--library-roundtrip" and i + 1 < args.size():
			out["library_roundtrip"] = args[i + 1]; i += 2
		elif a == "--library-shot" and i + 1 < args.size():
			out["library_shot"] = args[i + 1]; i += 2
		elif a == "--packs-roundtrip" and i + 1 < args.size():
			out["packs_roundtrip"] = args[i + 1]; i += 2
		elif a == "--packs-shot" and i + 1 < args.size():
			out["packs_shot"] = args[i + 1]; i += 2
		elif a == "--library-src" and i + 1 < args.size():
			out["library_src"] = args[i + 1]; i += 2
		elif a == "--assets-roundtrip" and i + 1 < args.size():
			out["assets_roundtrip"] = args[i + 1]; i += 2
		elif a == "--assets-shot" and i + 1 < args.size():
			out["assets_shot"] = args[i + 1]; i += 2
		elif a == "--workshop-roundtrip":
			out["workshop_roundtrip"] = true; i += 1
		elif a == "--workshop-shot" and i + 1 < args.size():
			out["workshop_shot"] = args[i + 1]; i += 2
		elif a == "--workshop-project" and i + 1 < args.size():
			out["workshop_project"] = args[i + 1]; i += 2
		elif a == "--settings-shot" and i + 1 < args.size():
			out["settings_shot"] = args[i + 1]; i += 2
		elif a == "--home-shot" and i + 1 < args.size():
			out["home_shot"] = args[i + 1]; i += 2
		elif a == "--theme" and i + 1 < args.size():
			out["theme_id"] = args[i + 1]; i += 2
		else:
			i += 1
	return out


static func _detect_bundled_storypack() -> String:
	var exe_dir: String = OS.get_executable_path().get_base_dir()
	var sp: String = exe_dir.path_join("game.storypack")
	if FileAccess.file_exists(sp):
		return sp
	var dir_pack: String = exe_dir.path_join("package")
	if FileAccess.file_exists(dir_pack.path_join("manifest.json")):
		return dir_pack
	return ""



func _apply_local_settings_before_first_frame() -> void:
	var info: Dictionary = StudioViewScript.DaemonClientScript._find_python_and_root()
	var root_dir: String = str(info.get("root", ""))
	var cfg_path: String = root_dir.path_join("workspaces/.studio_settings.json")
	var active_tid: String = "default_ink_dark"
	var sc: float = 1.0
	var res_str: String = ""
	if FileAccess.file_exists(cfg_path):
		var fa: FileAccess = FileAccess.open(cfg_path, FileAccess.READ)
		if fa != null:
			var parsed: Variant = JSON.parse_string(fa.get_as_text())
			fa.close()
			if typeof(parsed) == TYPE_DICTIONARY:
				active_tid = str((parsed as Dictionary).get("active_theme", active_tid))
				sc = float((parsed as Dictionary).get("ui_scale", 1.0))
				res_str = str((parsed as Dictionary).get("window_resolution", ""))
	if sc >= 0.7 and sc <= 2.2:
		UITheme.user_scale = sc
	var spec: Dictionary = ThemeRegistryScript.default_theme_spec()
	if plugin_host != null and plugin_host.themes_by_id.has(active_tid):
		spec = plugin_host.themes_by_id[active_tid]
	UITheme.apply(spec, sc)
	if DisplayServer.get_name() != "headless" and res_str != "":
		if res_str == "fullscreen":
			DisplayServer.window_set_mode(DisplayServer.WINDOW_MODE_FULLSCREEN)
		elif res_str == "maximized":
			DisplayServer.window_set_mode(DisplayServer.WINDOW_MODE_MAXIMIZED)
		elif "x" in res_str:
			var parts: PackedStringArray = res_str.split("x")
			if parts.size() == 2 and parts[0].is_valid_int() and parts[1].is_valid_int():
				var target_sz: Vector2i = Vector2i(parts[0].to_int(), parts[1].to_int())
				if DisplayServer.window_get_mode() != DisplayServer.WINDOW_MODE_WINDOWED:
					DisplayServer.window_set_mode(DisplayServer.WINDOW_MODE_WINDOWED)
				if DisplayServer.window_get_size() != target_sz:
					DisplayServer.window_set_size(target_sz)


func _enter_studio_mode(ext_url: String, ext_token: String, smoke_test: bool) -> void:
	_studio_audio = AudioDirector.new()
	_studio_audio.is_studio_audio = true
	add_child(_studio_audio)
	UITheme.sfx_hook = _studio_audio.play_ui_sfx
	UITheme.add_listener(_sync_studio_audio_theme)
	_apply_local_settings_before_first_frame()
	var parsed_boot: Dictionary = _parse_args()
	var skip_home: bool = bool(parsed_boot["no_home"]) or bool(parsed_boot["workshop_roundtrip"]) or str(parsed_boot["assets_roundtrip"]) != "" or str(parsed_boot["assets_shot"]) != "" or str(parsed_boot["library_roundtrip"]) != "" or str(parsed_boot["library_shot"]) != "" or str(parsed_boot["packs_roundtrip"]) != "" or str(parsed_boot["packs_shot"]) != "" or smoke_test or str(parsed_boot["repro_project"]) != "" or str(parsed_boot["studio_shots"]) != ""

	studio_layer = CanvasLayer.new()
	studio_layer.layer = 10
	studio_layer.visible = skip_home
	add_child(studio_layer)

	studio_view = StudioViewScript.new()
	studio_view.play_package_requested.connect(func(p: String, sc: String) -> void:
		_open_interactive_stage(p, sc, true, false)
	)
	studio_view.home_requested.connect(show_home)
	studio_layer.add_child(studio_view)

	_build_home(true, skip_home)
	var ok: bool = await studio_view.boot_studio(plugin_host, ext_url, ext_token)
	home_view.set_engine_state(ok, studio_view.daemon.base_url if ok else "")
	if not studio_view.project_catalog_loaded:
		home_view.set_catalog_status("暂时无法读取书籍目录。" if ok else "本地引擎未连接，暂时无法读取书籍目录。")
	_refresh_home()
	if ok:
		_load_home_extensions()
	if str(parsed_boot["packs_roundtrip"]) != "" and ok:
		var pr_code: int = await _run_packs_roundtrip(str(parsed_boot["packs_roundtrip"]))
		studio_view.daemon.stop_daemon()
		get_tree().quit(pr_code)
		return
	if str(parsed_boot["packs_shot"]) != "" and ok:
		await _capture_packs(str(parsed_boot["packs_shot"]), str(parsed_boot["workshop_project"]))
		studio_view.daemon.stop_daemon()
		get_tree().quit(0)
		return
	if str(parsed_boot["library_roundtrip"]) != "" and ok:
		var lr_code: int = await _run_library_roundtrip(str(parsed_boot["library_roundtrip"]), str(parsed_boot["library_src"]))
		studio_view.daemon.stop_daemon()
		get_tree().quit(lr_code)
		return
	if str(parsed_boot["library_shot"]) != "" and ok:
		await _capture_library(str(parsed_boot["library_shot"]), str(parsed_boot["workshop_project"]), str(parsed_boot["library_src"]))
		studio_view.daemon.stop_daemon()
		get_tree().quit(0)
		return
	if str(parsed_boot["assets_roundtrip"]) != "" and ok:
		var ar_code: int = await _run_assets_roundtrip(str(parsed_boot["assets_roundtrip"]))
		studio_view.daemon.stop_daemon()
		get_tree().quit(ar_code)
		return
	if str(parsed_boot["assets_shot"]) != "" and ok:
		await _capture_assets(str(parsed_boot["assets_shot"]), str(parsed_boot["workshop_project"]))
		studio_view.daemon.stop_daemon()
		get_tree().quit(0)
		return
	if bool(parsed_boot["workshop_roundtrip"]) and ok:
		var rt_code: int = await _run_workshop_roundtrip()
		studio_view.daemon.stop_daemon()
		get_tree().quit(rt_code)
		return
	if str(parsed_boot["workshop_shot"]) != "" and ok:
		await _capture_workshop(str(parsed_boot["workshop_shot"]), str(parsed_boot["workshop_project"]))
		studio_view.daemon.stop_daemon()
		get_tree().quit(0)
		return
	if str(parsed_boot["settings_shot"]) != "" and ok:
		await _capture_settings(str(parsed_boot["settings_shot"]))
		studio_view.daemon.stop_daemon()
		get_tree().quit(0)
		return
	if str(parsed_boot["home_shot"]) != "" and ok:
		await _capture_home(str(parsed_boot["home_shot"]))
		studio_view.daemon.stop_daemon()
		get_tree().quit(0)
		return
	var parsed_rp: Dictionary = _parse_args()
	if str(parsed_rp["repro_project"]) != "" and ok:
		var target_pid: String = str(parsed_rp["repro_project"])
		for idx in range(studio_view._projects.size()):
			if str(studio_view._projects[idx].get("project_id", "")) == target_pid:
				studio_view.project_list.select(idx)
				await studio_view._load_project_at(idx)
				break
		await get_tree().create_timer(0.25).timeout
		studio_view._on_play_pressed()
		if interactive_player.title_overlay.visible:
			interactive_player._start_fresh_from_title()
		interactive_player._dismiss_eyecatch_now()
		await get_tree().create_timer(0.45).timeout
		await RenderingServer.frame_post_draw
		if str(parsed_rp["screenshot"]) != "":
			var img: Image = get_viewport().get_texture().get_image()
			if img != null:
				img.save_png(str(parsed_rp["screenshot"]))
		var k_node: Control = interactive_player.stage_canvas.slots_by_char.values()[0]
		print("STUDIO_PLAY_REPRO chars=%d node_alpha=%.2f spr_mod=%s pos=%s" % [
			interactive_player.stage_canvas.slots_by_char.size(),
			k_node.modulate.a,
			str(k_node.get_node("BreathPivot/Sprite").modulate),
			str(k_node.position),
		])
		studio_view.daemon.stop_daemon()
		get_tree().quit(0)
		return
	if str(parsed_rp["studio_shots"]) != "" and ok:
		await _capture_studio_showcase(str(parsed_rp["studio_shots"]))
		studio_view.daemon.stop_daemon()
		get_tree().quit(0)
		return
	if smoke_test:
		var code: int = await _run_studio_smoke_test(ok)
		studio_view.daemon.stop_daemon()
		get_tree().quit(code)


func _build_home(engine_ok: bool, start_hidden: bool) -> void:
	home_layer = CanvasLayer.new()
	home_layer.layer = 15
	add_child(home_layer)
	home_view = HomeViewScript.new()
	home_view.set_catalog_status("正在加载书籍目录…", true)
	home_view.action_requested.connect(_on_home_action)
	studio_view.library_requested.connect(func() -> void: _open_library("workshop"))
	studio_view.library_back_requested.connect(func() -> void: _close_library())
	studio_view.packs_back_requested.connect(func() -> void: _close_packs())
	studio_view.fx_packs_requested.connect(func() -> void: _open_packs("workshop", "fx"))
	studio_view.model_state_changed.connect(func(ok: bool, demo: bool) -> void:
		home_view.set_model_state(ok, "演示模式" if demo else "")
	)
	studio_view.project_imported.connect(func(_pid: String) -> void:
		_enter_workshop()
		_refresh_home()
	)
	home_view.project_opened.connect(_on_home_project_opened)
	home_view.web_play_requested.connect(studio_view.preview_web)
	home_view.project_play_requested.connect(func(pack_dir: String) -> void:
		_open_interactive_stage(pack_dir, "", true, false)
	)
	home_view.project_delete_requested.connect(func(pid: String) -> void:
		await studio_view.delete_project_by_id(pid)
		_refresh_home()
	)
	home_view.project_meta_saved.connect(func(pid: String, patch: Dictionary) -> void:
		var ok_meta: bool = await studio_view.update_project_meta_by_id(pid, patch)
		_refresh_home()
		if ok_meta and home_view != null:
			home_view.show_prop_saved("作品属性已保存")
	)
	home_view.project_cover_picked.connect(func(pid: String, src_path: String) -> void:
		var tex: Texture2D = await studio_view.set_project_cover_by_id(pid, src_path)
		if tex != null and home_view != null:
			home_view.set_cover_texture(pid, tex)
			home_view.show_prop_saved("作品封面已更新")
	)
	home_layer.add_child(home_view)
	home_view.set_engine_state(engine_ok, studio_view.daemon.base_url if (engine_ok and studio_view.daemon != null) else "")
	_refresh_home()
	_set_studio_visible(false)
	home_layer.visible = not start_hidden
	if start_hidden:
		_set_studio_visible(true)
	if engine_ok:
		_load_home_extensions()


func _capture_home(shot_path: String) -> void:
	home_layer.visible = true
	_set_studio_visible(false)
	await get_tree().create_timer(0.4).timeout
	await RenderingServer.frame_post_draw
	if DisplayServer.get_name() != "headless":
		var img: Image = get_viewport().get_texture().get_image()
		if img != null:
			img.save_png(shot_path)
		for mode_i in [[1, "tiles"], [2, "list"]]:
			home_view.view_seg.select(int(mode_i[0]), true)
			await get_tree().create_timer(0.25).timeout
			await RenderingServer.frame_post_draw
			var im_m: Image = get_viewport().get_texture().get_image()
			if im_m != null:
				im_m.save_png("%s_%s.png" % [shot_path.get_basename(), str(mode_i[1])])
		home_view.view_seg.select(0, true)
		DisplayServer.window_set_size(Vector2i(1200, 760))
		await get_tree().create_timer(0.35).timeout
		await RenderingServer.frame_post_draw
		var im_n: Image = get_viewport().get_texture().get_image()
		if im_n != null:
			im_n.save_png("%s_narrow.png" % shot_path.get_basename())
	print("HOME_SHOT_OK entries=%d projects=%d" % [home_view.registry.entries_in("main").size(), home_view.projects_count()])


func _capture_workshop(shot_path: String, project_id: String) -> void:
	home_layer.visible = false
	_set_studio_visible(true)
	if project_id == "" and not studio_view.projects_snapshot().is_empty():
		project_id = str(studio_view.projects_snapshot()[0].get("project_id", ""))
	await studio_view.open_project_by_id(project_id, "overview")
	var base: String = shot_path.get_basename()
	for page_id in ["overview", "plan", "chapters", "characters", "stage"]:
		if not studio_view.pages.has_page(page_id):
			continue
		await studio_view.open_page(page_id)
		await get_tree().create_timer(0.5).timeout
		await RenderingServer.frame_post_draw
		if DisplayServer.get_name() != "headless":
			var img: Image = get_viewport().get_texture().get_image()
			if img != null:
				img.save_png("%s_%s.png" % [base, page_id])
	print("WORKSHOP_SHOT_OK project=%s pages=%d" % [project_id, studio_view.pages.ordered().size()])


func _capture_library(shot_path: String, project_id: String, src: String) -> void:
	home_layer.visible = false
	_set_studio_visible(true)
	await studio_view.open_project_by_id(project_id, "overview")
	await studio_view._on_library_preview(src)
	await studio_view._on_library_import({
		"source_dir": src, "library_id": "demo-pack", "name": "演示素材包", "kind": "background",
		"license_spdx": "CC0-1.0",
	})
	await studio_view._on_library_import({
		"source_dir": src, "library_id": "unknown-pack", "name": "来源不明的包", "kind": "portrait",
		"confirm_unknown_license": true,
	})
	await studio_view.open_library_view()
	await get_tree().create_timer(0.6).timeout
	await RenderingServer.frame_post_draw
	if DisplayServer.get_name() != "headless":
		var img: Image = get_viewport().get_texture().get_image()
		if img != null:
			img.save_png(shot_path)
	studio_view.library_view.open_import()
	await studio_view._on_library_preview(src)
	await get_tree().create_timer(0.5).timeout
	await RenderingServer.frame_post_draw
	if DisplayServer.get_name() != "headless":
		var img2: Image = get_viewport().get_texture().get_image()
		if img2 != null:
			img2.save_png(shot_path.get_basename() + "_import.png")
	studio_view.library_view.close_import()
	studio_view.close_library_view()
	await studio_view.open_project_by_id(project_id, "assets")
	for sub in ["background", "music"]:
		studio_view.assets_page.select_subpage(sub)
		await get_tree().create_timer(0.5).timeout
		await RenderingServer.frame_post_draw
		if DisplayServer.get_name() != "headless":
			var img3: Image = get_viewport().get_texture().get_image()
			if img3 != null:
				img3.save_png("%s_%s.png" % [shot_path.get_basename(), sub])
	print("LIBRARY_SHOT_OK")


func _run_packs_roundtrip(project_id: String) -> int:
	if studio_view.plan_page == null:
		push_error("Preset preview requires a source build with --experimental-work-plan")
		return 41
	await studio_view.open_project_by_id(project_id, "plan")
	var plan = studio_view.plan_page
	if plan._preset.item_count < 2 or plan._style.item_count < 2:
		push_error("missing project presets or styles")
		return 41
	plan._preset.select(1)
	plan._preset.item_selected.emit(1)
	if plan._apply.disabled:
		push_error("preset preview failed")
		return 41
	plan._apply.pressed.emit()
	while plan._busy or studio_view._page_requests.has("plan"):
		await get_tree().process_frame
	var after: Dictionary = await studio_view.daemon.request_json("GET", "/api/studio/packs?project_id=" + project_id)
	var active: Dictionary = after.get("active", {}) if typeof(after.get("active")) == TYPE_DICTIONARY else {}
	if str(active.get("preset", "")) == "":
		push_error("preset not applied: %s" % str(after))
		return 42
	plan._style.select(0)
	plan._style.item_selected.emit(0)
	if plan._save.disabled:
		push_error("style change not detected")
		return 43
	plan._save.pressed.emit()
	while plan._busy or studio_view._page_requests.has("plan"):
		await get_tree().process_frame
	var cleared: Dictionary = await studio_view.daemon.request_json("GET", "/api/studio/packs?project_id=" + project_id)
	if str((cleared.get("active", {}) as Dictionary).get("style", "x")) != "":
		push_error("style not cleared")
		return 43
	var libs_before: Dictionary = await studio_view.daemon.request_json("GET", "/api/studio/libraries?project_id=" + project_id)
	var lib_rows: Array = libs_before.get("libraries", [])
	if not lib_rows.is_empty():
		var lib_id: String = str(lib_rows[0].get("id", ""))
		await studio_view.open_library_view(true)
		await studio_view._on_library_plan_toggled(lib_id, true)
		var on_res: Dictionary = await studio_view.daemon.request_json("GET", "/api/studio/libraries?project_id=" + project_id)
		if on_res.get("libraries", [])[0].get("in_plan") != true:
			push_error("library not added to plan")
			return 44
		await studio_view._on_library_plan_toggled(lib_id, false)
		var off_res: Dictionary = await studio_view.daemon.request_json("GET", "/api/studio/libraries?project_id=" + project_id)
		if off_res.get("libraries", [])[0].get("in_plan") != false:
			push_error("library not removed from plan")
			return 45
	print("PACKS_ROUNDTRIP_OK")
	return 0


func _capture_packs(shot_path: String, project_id: String) -> void:
	home_layer.visible = false
	_set_studio_visible(true)
	await studio_view.open_project_by_id(project_id, "overview")
	await studio_view.open_packs_view()
	for kind in ["theme", "fx", "tools"]:
		studio_view.packs_view.select_kind(kind)
		await get_tree().create_timer(0.5).timeout
		await RenderingServer.frame_post_draw
		if DisplayServer.get_name() != "headless":
			var img: Image = get_viewport().get_texture().get_image()
			if img != null:
				img.save_png("%s_%s.png" % [shot_path.get_basename(), kind])
	print("PACKS_SHOT_OK")


func _run_library_roundtrip(project_id: String, src: String) -> int:
	await studio_view.open_project_by_id(project_id, "assets")
	await studio_view._on_library_preview(src)
	await studio_view._on_library_import({
		"source_dir": src, "library_id": "rt-pack", "name": "往返测试包", "kind": "portrait",
		"license_spdx": "CC0-1.0",
	})
	await studio_view.open_library_view()
	var libs: Array = studio_view.library_view._libraries.filter(func(lib: Dictionary) -> bool: return not lib.get("builtin", false))
	if libs.size() != 1:
		push_error("expected 1 library, got %d" % libs.size())
		return 31
	var plan: Dictionary = await studio_view.daemon.request_json(
		"POST", "/api/studio/projects/%s/assets/libraries" % project_id, {"libraries": ["rt-pack"]}
	)
	if int(plan.get("_status", 0)) != 200:
		push_error("plan failed: %s" % str(plan))
		return 32
	await studio_view._on_rebuild_assets()
	var media: Dictionary = await studio_view.daemon.request_json("GET", "/api/studio/projects/%s/media" % project_id)
	var assets: Dictionary = await studio_view.daemon.request_json("GET", "/api/studio/projects/%s/assets" % project_id)
	var lib_hits: int = 0
	for it in assets.get("items", []):
		if str(it.get("state", "")) == "lib":
			lib_hits += 1
	print("LIBRARY_ROUNDTRIP_OK libs=%d lib_hits=%d bg=%d" % [libs.size(), lib_hits, (media.get("backgrounds", []) as Array).size()])
	return 0 if lib_hits > 0 else 33


func _capture_assets(shot_path: String, project_id: String) -> void:
	home_layer.visible = false
	_set_studio_visible(true)
	var clean_pid: String = project_id
	var sub_mode: String = ""
	if project_id.find(":") != -1:
		var sp_parts: PackedStringArray = project_id.split(":", false, 1)
		clean_pid = sp_parts[0]
		sub_mode = sp_parts[1]
	await studio_view.open_project_by_id(clean_pid, "assets")
	await get_tree().create_timer(0.5).timeout
	if sub_mode == "inspector" and studio_view.assets_page.has_method("open_inspector_for_expression"):
		studio_view.assets_page.open_inspector_for_expression("angry")
	elif sub_mode in ["outfit", "age", "base"]:
		studio_view.assets_page._cur_var_group = sub_mode
		studio_view.assets_page._render()
	await get_tree().create_timer(0.4).timeout
	await RenderingServer.frame_post_draw
	if DisplayServer.get_name() != "headless":
		var img: Image = get_viewport().get_texture().get_image()
		if img != null:
			img.save_png(shot_path)
	print("ASSETS_SHOT_OK project=%s" % project_id)


func _run_assets_roundtrip(project_id: String) -> int:
	await studio_view.open_project_by_id(project_id, "assets")
	var page: Control = studio_view.assets_page
	var chars: Array = page._data.get("characters", [])
	if chars.is_empty():
		push_error("no characters on assets page")
		return 21
	var cid: String = str(chars[0].get("id", ""))
	var gaps_before: int = (chars[0].get("gaps", []) as Array).size()
	await studio_view._on_make_candidates(cid)
	chars = page._data.get("characters", [])
	var cands: Array = chars[0].get("candidates", [])
	if cands.size() != 4:
		push_error("expected 4 candidates, got %d" % cands.size())
		return 22
	await studio_view._on_adopt_candidate(cid, "default", "neutral", str(cands[0].get("id", "")))
	chars = page._data.get("characters", [])
	if not bool(chars[0].get("has_reference", false)):
		push_error("reference not set after adopt")
		return 23
	await studio_view._on_generate_assets(cid, "default", [], true)
	await studio_view._on_rebuild_assets()
	chars = page._data.get("characters", [])
	var gaps_after: int = (chars[0].get("gaps", []) as Array).size()
	print("ASSETS_ROUNDTRIP_OK character=%s gaps_before=%d gaps_after=%d" % [cid, gaps_before, gaps_after])
	return 0 if gaps_after < gaps_before else 24


func _run_workshop_roundtrip() -> int:
	var dlg: Control = studio_view.import_dialog
	dlg.mode_tabs.current_tab = 1
	dlg.title_edit.text = "工坊往返测试"
	dlg.chapter_mode_opt.select(0)
	dlg.text_edit.text = "第一章 雪夜\n\n沈舟握紧断剑说道：“今夜风雪太急。”\n\n苏晚晴低声道：“当心门外有人。”\n\n第二章 古刹\n\n钟声悠远，沈舟叹道：“十年血仇。”\n"
	await studio_view._on_import_submitted(dlg.build_payload())
	var pid: String = studio_view.current_project_id()
	if pid == "":
		return 11
	await studio_view.open_page("overview")
	await studio_view._on_auto_exploration_changed(true)
	await studio_view._on_select_story_chapters(true)
	var rows: Array = studio_view.chapters_page._rows
	if rows.size() != 2:
		push_error("expected 2 chapters, got %d" % rows.size())
		return 12
	var picked: Array = studio_view.chapters_page._picked_indices()
	if not await studio_view._on_generate_chapters([0], false, false, "trial"):
		push_error("quick trial did not open")
		return 26
	if interactive_player == null or not player_layer.visible or interactive_player.quick_fix.is_valid():
		push_error("quick trial did not open an isolated package")
		return 27
	interactive_player.exit_to_studio_requested.emit()
	if not studio_layer.visible or picked != studio_view.chapters_page._picked_indices():
		push_error("returning from trial lost the chapter selection")
		return 28
	await studio_view._on_generate_chapters([0])
	var board: StoryboardPanel = studio_view.storyboard_panel
	if studio_view._current_page != "stage" or board._scenes.is_empty() or board._chapter_id != "ch_0001":
		push_error("first chapter screenplay did not open in its chapter")
		return 14
	await studio_view.open_page("chapters")
	var entry: String = str(studio_view.chapters_page._rows[0].get("scene_id", ""))
	if entry == "" or not studio_view.chapters_page.fill_visuals_btn.is_visible_in_tree():
		push_error("first chapter playback or asset gaps unavailable")
		return 15
	await studio_view.open_page("stage")
	board.focus_chapter(1)
	if not board._scenes.is_empty() or board.generate_chapter_btn.disabled:
		push_error("ungenerated chapter is not available from the storyboard")
		return 16
	await studio_view._on_generate_chapters([1], true)
	if board._scenes.is_empty() or board._chapter_id != "ch_0002" or board._scenes.any(func(sc: Dictionary) -> bool: return sc["chapter_id"] != "ch_0002"):
		push_error("additional chapter storyboard was not generated and filtered")
		return 17
	await studio_view.open_page("chapters")
	var combined: Array = studio_view.chapters_page._rows
	if str(combined[0].get("scene_id", "")) != entry or not bool(combined[1].get("in_project", false)):
		push_error("chapters not combined with stable playback address")
		return 18
	for _i in range(40):
		await get_tree().create_timer(0.15).timeout
		var wk: Dictionary = await studio_view.daemon.request_json("GET", "/api/studio/projects/" + pid + "/work")
		var states: Array = []
		for k in (wk.get("chapters", {}) as Dictionary).keys():
			states.append(str(wk["chapters"][k].get("state", "")))
		if not states.is_empty() and not states.has("queued") and not states.has("running"):
			break
	await studio_view.open_page("overview")
	if not studio_view.overview_page.auto_exploration.button_pressed:
		push_error("automatic exploration setting did not survive chapter generation")
		return 13
	var checks: Array = []
	for c in studio_view.overview_page.publish_section.checks_box.get_children():
		checks.append(c)
	await studio_view.open_page("characters")
	var cast_panel: StudioCharacterPanel = studio_view.char_panel
	if cast_panel._characters.is_empty():
		push_error("first project has no visible cast")
		return 19
	var cid: String = str(cast_panel._characters[0]["id"])
	cast_panel.set_portrait_preview(cid, "neutral", GradientTexture2D.new())
	dlg.title_edit.text = "空白角色项目"
	dlg.text_edit.text = "第一章 海边\n\n林新说道：“今天没有风。”"
	await studio_view._on_import_submitted(dlg.build_payload())
	if studio_view.current_project_id() == pid or not cast_panel._preview_cache.is_empty() or not cast_panel._load_view.visible:
		push_error("previous cast or portrait remained after switching projects")
		return 20
	await studio_view.open_page("characters")
	if not cast_panel._characters.is_empty() or cast_panel._portrait_rect.texture != null or cast_panel._load_view.visible:
		push_error("empty project displayed another project's cast or stayed loading")
		return 21
	var preview_pid: String = studio_view.current_project_id()
	var preview: Dictionary = await studio_view.daemon.request_json(
		"POST", "/api/studio/projects/%s/chapters" % preview_pid, {"chapter_indices": [0], "offline": true}
	)
	if int(preview.get("_status", 0)) != 202:
		push_error("independent preview was not queued")
		return 22
	var preview_job: Dictionary = await studio_view._poll_job(str(preview.get("job_id", "")), "试玩生成")
	if str(preview_job.get("status", "")) != "succeeded":
		push_error("independent preview could not be generated")
		return 23
	await studio_view.open_page("assets")
	var preview_indices: Array = studio_view.assets_page._preview_indices
	if preview_indices.size() != 1 or int(preview_indices[0]) != 0 or not is_instance_valid(studio_view.assets_page._source_action):
		push_error("assets did not offer to reuse the preview: indices=%s tab=%s" % [preview_indices, studio_view.assets_page._subpage])
		return 24
	await studio_view._on_generate_chapters([0], false, false, "reuse")
	if not studio_view.assets_page._pack_ready or studio_view.assets_page._data.get("characters", []).is_empty():
		push_error("preview chapters were not made available in assets")
		return 25
	print("WORKSHOP_ROUNDTRIP_OK chapters=%d publish_rows=%d" % [rows.size(), checks.size()])
	return 0


func _capture_settings(shot_path: String) -> void:
	home_layer.visible = true
	_set_studio_visible(false)
	await studio_view.open_settings_dialog()
	studio_view.settings_dialog._active_sec = "display"
	studio_view.settings_dialog._apply_section_filter()
	studio_view.settings_dialog._rebuild_overview_table(studio_view.settings_dialog._loaded)
	await get_tree().create_timer(0.4).timeout
	await RenderingServer.frame_post_draw
	if DisplayServer.get_name() != "headless":
		var img: Image = get_viewport().get_texture().get_image()
		if img != null:
			img.save_png(shot_path)
	# 模拟用户修改分辨率为 1280x720 + 150% 缩放后关闭，再重新打开设置弹窗！
	studio_view.settings_dialog.close()
	await get_tree().create_timer(0.25).timeout
	DisplayServer.window_set_mode(DisplayServer.WINDOW_MODE_WINDOWED)
	DisplayServer.window_set_size(Vector2i(1280, 720))
	UITheme.user_scale = 1.35
	studio_view.apply_theme_by_id("default_ink_dark")
	await get_tree().create_timer(0.25).timeout
	await studio_view.open_settings_dialog()
	await get_tree().create_timer(0.35).timeout
	await RenderingServer.frame_post_draw
	if DisplayServer.get_name() != "headless":
		var img_reopen: Image = get_viewport().get_texture().get_image()
		if img_reopen != null:
			img_reopen.save_png(shot_path.get_basename() + "_reopen_720p.png")
	print("SETTINGS_SHOT_OK cards=%d card_pos=%s card_size=%s vp=%s" % [
		studio_view.settings_dialog._cards_box.get_child_count(),
		str(studio_view.settings_dialog.card.position),
		str(studio_view.settings_dialog.card.size),
		str(get_viewport().get_visible_rect().size),
	])


func _open_library(return_to: String = "home") -> void:
	_global_return_to = return_to
	home_layer.visible = false
	_set_studio_visible(true)
	studio_view.open_library_view(return_to == "workshop")


func _open_packs(return_to: String = "home", kind: String = "theme") -> void:
	_global_return_to = return_to
	home_layer.visible = false
	_set_studio_visible(true)
	await studio_view.open_packs_view(kind, return_to == "workshop")
	if studio_view.packs_view != null:
		if return_to == "workshop":
			studio_view.packs_view.set_back_target("返回工坊", "arrow-left")
		else:
			studio_view.packs_view.set_back_target("大厅", "home")


func _close_packs() -> void:
	studio_view.close_packs_view()
	if _global_return_to == "workshop":
		home_layer.visible = false
		_set_studio_visible(true)
		await studio_view.refresh_current_page(false)
	else:
		show_home()


func _close_library() -> void:
	studio_view.close_library_view()
	if _global_return_to == "workshop":
		home_layer.visible = false
		_set_studio_visible(true)
		await studio_view.refresh_current_page(false)
	else:
		show_home()


func _set_studio_visible(on: bool) -> void:
	if studio_layer != null:
		studio_layer.visible = on


func _refresh_home() -> void:
	if home_view == null or studio_view == null:
		return
	var snap: Array = studio_view.projects_snapshot()
	if snap != _home_project_cards:
		_home_project_cards = snap
		home_view.set_projects(snap)
		for p in snap:
			if typeof(p) == TYPE_DICTIONARY and bool(p.get("has_cover", false)):
				var pid: String = str(p.get("project_id", ""))
				var wdir: String = str(p.get("workspace_dir", ""))
				var cov_f: String = wdir.path_join("cover.png")
				if FileAccess.file_exists(cov_f):
					var im: Image = Image.new()
					if im.load(cov_f) == OK:
						home_view.set_cover_texture(pid, ImageTexture.create_from_image(im))
	var cur: String = studio_view.current_project_id()
	if cur != "":
		home_view.set_recent(cur)
	if studio_view.project_catalog_loaded:
		home_view.set_catalog_status("")
	home_view.set_model_state(studio_view.model_configured, "")


func _load_home_extensions() -> void:
	for mf in plugin_host.addon_manifests:
		if not bool(mf.get("enabled", true)):
			continue
		var items: Variant = mf.get("home_entries", [])
		if typeof(items) == TYPE_ARRAY:
			home_view.register_extension_entries(items, str(mf.get("id", "addon")))


func show_home() -> void:
	_set_studio_visible(false)
	if player_layer != null:
		player_layer.visible = false
	home_layer.visible = true
	_refresh_home()


func _enter_workshop() -> void:
	home_layer.visible = false
	_set_studio_visible(true)


func _on_home_project_opened(project_id: String, page: String = "") -> void:
	if _opening_workshop:
		return
	_opening_workshop = true
	var opened: bool = await studio_view.open_project_by_id(project_id, page, false)
	_opening_workshop = false
	if not opened:
		home_view.begin_workshop_loading(project_id)
	home_view.finish_workshop_loading(opened)
	if opened:
		_enter_workshop()


func _on_home_action(action: String, payload: Dictionary) -> void:
	match action:
		"continue":
			var cur: String = studio_view.current_project_id()
			var snap: Array = studio_view.projects_snapshot()
			if cur == "" and not snap.is_empty():
				cur = str(snap[0].get("project_id", ""))
			if cur != "":
				_on_home_project_opened(cur)
			else:
				_enter_workshop()
				studio_view.open_import_dialog()
		"import":
			studio_view.open_import_dialog()
		"library":
			_open_library()
		"plan":
			_on_home_project_opened(str(payload.get("project_id", "")), "plan")
		"shelf":
			pass
		"play_pack":
			studio_view.open_pack_file_dialog()
		"mods":
			_open_packs()
		"settings":
			await studio_view.open_settings_dialog()
		"quit":
			_request_quit.call_deferred()


func _ensure_interactive_player() -> void:
	if player_layer != null:
		return
	player_layer = CanvasLayer.new()
	player_layer.layer = 20
	add_child(player_layer)
	interactive_player = InteractivePlayerScript.new()
	interactive_player.plugin_host = plugin_host
	interactive_player.quit_requested.connect(_request_quit, CONNECT_DEFERRED)
	interactive_player.exit_to_studio_requested.connect(func() -> void:
		get_tree().root.content_scale_mode = Window.CONTENT_SCALE_MODE_DISABLED
		player_layer.visible = false
		UITheme.user_scale = _saved_studio_scale
		if studio_view != null:
			UITheme.sfx_hook = _studio_audio.play_ui_sfx
			var cur_tid: String = studio_view._theme_ids[studio_view.theme_selector.selected] if studio_view.theme_selector != null and studio_view.theme_selector.selected >= 0 and studio_view.theme_selector.selected < studio_view._theme_ids.size() else "default_ink_dark"
			studio_view.apply_theme_by_id(cur_tid)
		if _stage_return_to == "home" and home_layer != null:
			if studio_layer != null:
				studio_layer.visible = false
			home_layer.visible = true
			_refresh_home()
		elif studio_layer != null:
			if home_layer != null:
				home_layer.visible = false
			studio_layer.visible = true
	)
	player_layer.add_child(interactive_player)
	plugin_host.bind_stage_player(interactive_player)


func _open_interactive_stage(pkg_path: String, start_scene: String, from_studio: bool, skip_title: bool = false) -> bool:
	if from_studio:
		_saved_studio_scale = UITheme.user_scale
		if home_layer != null and home_layer.visible:
			_stage_return_to = "home"
		else:
			_stage_return_to = "workshop"
	get_tree().root.content_scale_mode = Window.CONTENT_SCALE_MODE_CANVAS_ITEMS
	get_tree().root.content_scale_aspect = Window.CONTENT_SCALE_ASPECT_EXPAND
	get_tree().root.content_scale_size = Vector2i(1920, 1080)
	_ensure_interactive_player()
	if from_studio and interactive_player != null and interactive_player.has_method("set_host_return_target"):
		interactive_player.set_host_return_target(_stage_return_to)
	if home_layer != null and from_studio:
		home_layer.visible = false
	if studio_layer != null and from_studio:
		studio_layer.visible = false
	player_layer.visible = true

	var fb_theme: Dictionary = ThemeRegistryScript.default_theme_spec()
	var cli_tid: String = str(_parse_args().get("theme_id", ""))
	if cli_tid != "" and plugin_host != null and plugin_host.themes_by_id.has(cli_tid):
		fb_theme = plugin_host.themes_by_id[cli_tid]
	if studio_view != null and studio_view.theme_selector.selected >= 0:
		var tid: String = studio_view._theme_ids[studio_view.theme_selector.selected]
		if plugin_host.themes_by_id.has(tid):
			fb_theme = plugin_host.themes_by_id[tid]
	interactive_player.quick_fix = Callable()
	if from_studio and studio_view != null and _stage_return_to == "workshop" and pkg_path == str(studio_view._current_project.get("pack_dir", "")):
		interactive_player.quick_fix = studio_view.apply_playback_fix.bind(studio_view.current_project_id())
	return interactive_player.start_package(pkg_path, start_scene, from_studio, fb_theme, skip_title)


func _run_headless_trace(pkg_path: String, start_scene: String, trace_path: String) -> void:
	var loader: Node = PackageLoaderScript.new()
	var runner: Node = StoryRunnerScript.new()
	add_child(loader)
	add_child(runner)
	var pkg: Dictionary = loader.load_package(pkg_path)
	if pkg.is_empty():
		get_tree().quit(1)
		return
	var trace_entries: Array[Dictionary] = runner.run_package(pkg, start_scene, true)
	if trace_path != "":
		var out: FileAccess = FileAccess.open(trace_path, FileAccess.WRITE)
		if out != null:
			for item in trace_entries:
				out.store_line(JSON.stringify(item))
			out.close()
	loader.queue_free()
	runner.queue_free()
	await get_tree().process_frame
	get_tree().quit(0)


func _run_studio_smoke_test(boot_ok: bool) -> int:
	if not boot_ok:
		push_error("Studio boot failed in smoke test")
		return 1
	if studio_view._theme_ids.size() < 2:
		push_error("Expected >=2 themes, got: %d" % studio_view._theme_ids.size())
		return 2
	studio_view.apply_theme_by_id("xuanzhi_light")

	show_home()
	home_view.set_projects([])
	if home_view.empty_state == null or home_view._demo_poster == null:
		push_error("Missing showcase on the empty shelf")
		return 17
	home_view.empty_state.action_pressed.emit()
	await get_tree().process_frame
	if interactive_player == null or interactive_player.pkg.is_empty() or not interactive_player.title_overlay.visible:
		push_error("Cannot open the bundled story from Home")
		return 18
	var brief_count := 0
	for scene in interactive_player.pkg.scenes.values():
		for block in scene.blocks:
			if block.get("extensions", {}).has("n2s.brief"):
				brief_count += 1
	if brief_count == 0 or interactive_player.pkg.manifest.get("visibility") != "public":
		push_error("Expected a public showcase with stage briefs")
		return 19
	print("SHOWCASE_OK briefs=%d" % brief_count)
	interactive_player._on_exit_pressed()
	_enter_workshop()

	var dlg: Control = studio_view.import_dialog
	if not OS.has_feature("editor") and (studio_view.pages.has_page("plan") or dlg.preset_opt != null or ResourceLoader.exists("res://scripts/workshop/plan_page.gd")):
		push_error("Unreleased work plan included in the exported Studio")
		return 16
	dlg.mode_tabs.current_tab = 1
	dlg.title_edit.text = "真机冒烟测试篇"
	dlg.chapter_mode_opt.select(1)
	dlg.text_edit.text = "第一章 雪夜\n\n沈舟握紧断剑说道：“今夜风雪太急。”\n\n苏晚晴低声道：“当心门外有人。”\n"
	await studio_view._on_import_submitted(dlg.build_payload())
	if str(studio_view._current_project.get("phase", "")) != "imported":
		return 3
	if studio_view.page_bar.current() != "overview" or not studio_layer.visible:
		push_error("Import did not open the workshop overview")
		return 13

	await studio_view._start_job("extract_characters", true, true)
	if str(studio_view._current_project.get("phase", "")) != "characters_ready":
		return 4

	await studio_view._start_job("build_story", true, false)
	if not bool(studio_view._current_project.get("playable", false)):
		push_error("Story build did not produce playable pack")
		return 5

	await studio_view.open_page("stage")
	var stage_serial: int = studio_view._stage_refresh_serial
	show_home()
	home_view.next_btn.pressed.emit()
	await get_tree().process_frame
	if studio_view._stage_refresh_serial != stage_serial:
		push_error("Resuming the same work reloaded the stage")
		return 15
	if home_layer.visible or not studio_layer.visible or studio_view.page_bar.current() != "stage" or home_view._workshop_loading.visible:
		push_error("Resuming the same work did not restore the previous page")
		return 14

	studio_view._on_play_pressed()
	await get_tree().process_frame
	if interactive_player == null or interactive_player.pkg.is_empty():
		push_error("Interactive stage failed to load .storypack build directory")
		return 6
	if not interactive_player.title_overlay.visible:
		push_error("Title screen should be visible on fresh launch")
		return 7

	interactive_player.settings_modal.prefs["title_cards"] = "off"
	interactive_player._start_fresh_from_title()
	if interactive_player.eyecatch_overlay.visible or interactive_player.center_narration.visible:
		push_error("Opening chapter heading should appear in the dialogue box with title cards off")
		return 8
	await get_tree().process_frame

	if interactive_player.body_rtl.text == "" and interactive_player.center_overlay.text == "":
		push_error("Interactive stage did not render initial line")
		return 9

	interactive_player.step_forward()
	interactive_player.step_forward()
	await get_tree().process_frame
	interactive_player._open_flowchart()
	if not interactive_player.flowchart_modal.visible:
		return 11
	interactive_player._open_flowchart()
	interactive_player._open_codex()
	if not interactive_player.codex_modal.visible:
		return 12
	interactive_player._open_codex()
	interactive_player.save_to_slot("slot_01")
	interactive_player.load_from_slot("slot_01")
	interactive_player.quick_save()
	interactive_player.quick_load()
	interactive_player.step_backward()
	interactive_player._on_exit_pressed()
	if not studio_layer.visible:
		return 10

	print("STUDIO_SMOKE_OK themes=%d played_line=%s" % [
		studio_view._theme_ids.size(),
		(interactive_player.body_rtl.text if interactive_player.body_rtl.text != "" else interactive_player.center_overlay.text).substr(0, 12)
	])
	return 0


func _capture_studio_showcase(out_dir: String) -> void:
	studio_view.apply_theme_by_id(str(_parse_args().get("theme_id", "")) if str(_parse_args().get("theme_id", "")) != "" else "default_ink_dark")
	var dlg: Control = studio_view.import_dialog
	dlg.mode_tabs.current_tab = 1
	dlg.title_edit.text = "风雪夜归录"
	dlg.chapter_mode_opt.select(0)
	dlg.text_edit.text = (
		"第一章 断桥客栈\n\n"
		+ "寒雨拍打着破旧的木窗，大堂烛火摇曳不定。\n\n"
		+ "沈青崖按住剑柄低声道：“师姐，今夜渡口已有金刀门暗桩埋伏。”\n\n"
		+ "苏映雪凝眉答道：“无妨，断剑残片既已到手，天亮前必出临安。”\n\n"
		+ "店小二端着热茶走近笑道：“二位客官，风雪太急，且饮杯热茶暖身。”\n\n"
		+ "第二章 古刹寒钟\n\n"
		+ "五更时分，城外寒山古刹钟声悠远，积雪没过石阶。\n\n"
		+ "沈青崖回首望向城楼叹道：“十年血仇，终有一日水落石出。”\n"
	)
	await studio_view._on_import_submitted(dlg.build_payload())
	await studio_view.open_page("chapters")
	await get_tree().create_timer(0.35).timeout
	await RenderingServer.frame_post_draw
	get_viewport().get_texture().get_image().save_png(out_dir.path_join("09_studio_s0.png"))

	var fe_idx: int = -1
	for i in range(studio_view._projects.size()):
		if str(studio_view._projects[i].get("project_id", "")) == "full_eval":
			fe_idx = i
			break
	if fe_idx >= 0:
		studio_view.project_list.select(fe_idx)
		await studio_view._load_project_at(fe_idx)
	else:
		await studio_view._start_job("extract_characters", true, true)
		await studio_view._start_job("build_story", true, false)

	await studio_view.open_page("characters")
	if studio_view.char_panel.char_list.item_count > 1:
		studio_view.char_panel.char_list.select(1)
		studio_view.char_panel._on_item_selected(1)
	await get_tree().create_timer(0.30).timeout
	await RenderingServer.frame_post_draw
	get_viewport().get_texture().get_image().save_png(out_dir.path_join("10_studio_cast.png"))

	await studio_view.open_page("stage")
	if studio_view.storyboard_panel.scenes_list.item_count > 2:
		studio_view.storyboard_panel.scenes_list.select(2)
		studio_view.storyboard_panel._on_scene_idx_selected(2)
		await get_tree().create_timer(0.35).timeout
	var target_seg_i: int = mini(6, studio_view.storyboard_panel.segments_list.item_count - 1)
	if target_seg_i >= 0:
		studio_view.storyboard_panel.segments_list.select(target_seg_i)
		studio_view.storyboard_panel._on_segment_idx_selected(target_seg_i)
		await get_tree().create_timer(0.35).timeout
	await RenderingServer.frame_post_draw
	get_viewport().get_texture().get_image().save_png(out_dir.path_join("11_studio_storyboard.png"))

	await studio_view.open_page("tools")
	await studio_view._on_run_studio_tool("voice_pack_scaffold", {"generate_synth_preview": true, "max_preview_lines": 6})
	await get_tree().create_timer(0.30).timeout
	await RenderingServer.frame_post_draw
	get_viewport().get_texture().get_image().save_png(out_dir.path_join("stage4_studio_extensions.png"))

	await studio_view.open_page("chapters")
	studio_view.import_dialog.open_modal()
	studio_view.import_dialog._load_sample()
	await get_tree().create_timer(0.5).timeout
	await RenderingServer.frame_post_draw
	get_viewport().get_texture().get_image().save_png(out_dir.path_join("12_studio_import.png"))
	studio_view.import_dialog._toggle_advanced()
	await get_tree().create_timer(0.4).timeout
	await RenderingServer.frame_post_draw
	get_viewport().get_texture().get_image().save_png(out_dir.path_join("12b_studio_import_adv.png"))
	studio_view.import_dialog.close()

	studio_view.settings_dialog.load_from_dict({"base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat", "api_key": "sk-********", "allow_remote": false})
	studio_view.settings_dialog.set_status("连通成功：模型 deepseek-chat，耗时 812 ms", "success")
	studio_view.settings_dialog.open()
	await get_tree().create_timer(0.4).timeout
	await RenderingServer.frame_post_draw
	get_viewport().get_texture().get_image().save_png(out_dir.path_join("13_studio_settings.png"))
	studio_view.settings_dialog.close()

