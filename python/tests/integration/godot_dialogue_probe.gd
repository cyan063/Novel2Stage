extends SceneTree


class ProbePlayer extends "res://scripts/stage/interactive_player.gd":
	var advances: int = 0

	func step_forward() -> void:
		advances += 1
		_waiting_advance = false


func _initialize() -> void:
	call_deferred("_run")


func _require(condition: bool, message: String) -> bool:
	if not condition:
		push_error(message)
		UITheme.shutdown()
		quit(1)
	return condition


func _sample_speaker_motion(stage: Control, pivot: Control, fps: int) -> Vector4:
	stage._cam_cur_zoom = stage.CAMERA_REST_ZOOM
	stage._cam_cur_x = 0.0
	pivot.scale = Vector2.ONE
	var portrait: TextureRect = pivot.get_node("Sprite")
	portrait.self_modulate = Color(0.6, 0.6, 0.6)
	for frame in range(fps / 5):
		stage._process(1.0 / fps)
	return Vector4(stage.camera_rig.scale.x, stage.camera_rig.position.x, pivot.scale.x, portrait.self_modulate.r)


func _check_portrait_layout(stage: StageCanvas) -> bool:
	for pose in ["neutral", "happy"]:
		var texture := GradientTexture2D.new()
		texture.width = 200 if pose == "happy" else 40
		texture.height = 100
		stage.loader._tex_cache[pose] = texture
		stage.pkg.assets_by_id["ch.actor." + pose] = {
			"file": pose, "extensions": {"sprite_metrics": {
				"visual_scale": 0.75, "bottom_offset_pct": 20.0 if pose == "happy" else 0.0,
			}},
		}
	var point := {"x": 0.5, "depth": 0.8}
	stage.show_or_update_character("actor", "M", "neutral", "default", "right", false, "", "cut", 0, false, point)
	var sprite: TextureRect = stage.slots_by_char.actor.get_node("BreathPivot/Sprite")
	var floor_y := (stage.char_layer.get_global_transform() * Vector2(0, stage._vp_size().y)).y
	for pose in ["neutral", "happy"]:
		stage.set_character_expression("actor", pose)
		var edge := Vector2(0.5, 0.8 if pose == "happy" else 1.0)
		if not _require(is_equal_approx(stage._portrait_uv_to_global(sprite, edge).y, floor_y),
			"The visible bottom stays anchored across depth, aspect ratios and per-expression padding."):
			return false
	stage.apply_scene_atmosphere({"extensions": {"n2s.stage_framing": "wide"}})
	var near := stage._slot_target_pos("M")
	var far := stage._slot_target_pos("M", 0.0, point)
	return _require(far.y < near.y and near.y + stage._slot_size().y < stage._vp_size().y,
		"Wide shots retain perspective on the stage floor.")


func _run() -> void:
	var player := ProbePlayer.new()
	root.add_child(player)
	player.set_process(false)
	player.settings_modal.set_process(false)

	player.dialogue_ui.present("thought", "", Color.WHITE)
	player.dialogue_ui.set_text("[b]" + "字".repeat(166) + "[/b]")
	player._start_typing(60.0)
	var tween: Tween = player._typing_tween
	tween.pause()
	tween.custom_step(2.21)
	if not _require(
		player.body_rtl.visible_characters_behavior == TextServer.VC_CHARS_AFTER_SHAPING
		and player.body_rtl.get_total_character_count() == 168
		and player.body_rtl.visible_characters == 132,
		"Long rich-text lines should reveal their displayed characters at the selected speed."
	):
		return

	player.auto_mode = true
	player._waiting_advance = true
	player.settings_modal.prefs["auto_delay"] = 0.6
	player._reset_auto_wait()
	player._process(2.0)
	if not _require(player.advances == 0, "Auto playback must wait while text is revealing."):
		return
	tween.custom_step(0.7)
	if not _require(
		player._typing_tween == null and player.body_rtl.visible_characters == -1,
		"Finishing the tween should reveal the whole line."
	):
		return
	player._process(0.59)
	if not _require(player.advances == 0, "Auto playback must apply the full delay after reveal."):
		return
	player._process(0.02)
	if not _require(player.advances == 1, "Auto playback should advance after the delay."):
		return

	Engine.max_fps = 75
	var prefs: Dictionary = player.settings_modal.prefs
	prefs["fps_limit"] = 60
	if not _require(player.start_package(OS.get_cmdline_user_args()[0]), "Could not open the sample package."):
		return
	if not _require(Engine.max_fps == 60, "The saved FPS limit should apply on entering playback."):
		return
	prefs["fps_limit"] = 120
	player.settings_modal.prefs_changed.emit(prefs, "fps_limit")
	if not _require(Engine.max_fps == 120, "The FPS limit should update during playback."):
		return
	var stage: Control = player.stage_canvas
	stage.set_process(false)
	stage.set_speaker_motion_enabled(true)
	stage.show_or_update_character("char_runtu", "L1", "sad", "default", "right", false, "", "cut")
	stage.show_or_update_character("char_narrator", "L2", "neutral", "default", "left", false, "", "cut")
	var home: Vector2 = stage._slot_target_pos("L1")
	if not _require(stage._slot_target_pos("L1", -0.04) == home and stage._slot_target_pos("L1", 0.04).x > home.x,
		"Only a step toward the occupied adjacent slot should be blocked."):
		return
	stage.show_or_update_character("char_narrator", "R1", "neutral", "default", "left", false, "", "cut")
	stage.focus_character("char_runtu", "sad")
	stage.set_camera_focus("char_runtu")
	var pivot: Control = stage.slots_by_char["char_runtu"].get_node("BreathPivot")
	var portrait: TextureRect = pivot.get_node("Sprite")
	var bottom := Vector2(0.5, 1.0)
	stage._process(0.0)
	var bottom_y: float = stage._portrait_uv_to_global(portrait, bottom).y
	var motion_60: Vector4 = _sample_speaker_motion(stage, pivot, 60)
	var motion_120: Vector4 = _sample_speaker_motion(stage, pivot, 120)
	if not _require(
		motion_60.y > 0.0 and motion_60.z > 1.0 and motion_60.is_equal_approx(motion_120),
		"Horizontal camera motion, portrait scale and focus tint should match at 60 and 120 FPS."
	):
		return
	stage.focus_character("char_narrator", "neutral")
	stage.set_camera_focus("char_narrator")
	var bottom_stable: bool = true
	for frame in range(120):
		stage._process(1.0 / 60.0)
		bottom_stable = bottom_stable and absf(stage._portrait_uv_to_global(portrait, bottom).y - bottom_y) < 0.001
	if not _require(
		bottom_stable and is_zero_approx(pivot.position.y) and is_zero_approx(stage.camera_rig.position.y),
		"Speaker changes should keep the portrait bottom and camera height fixed."
	):
		return
	stage.play_action("char_runtu", "nod")
	var nod: Tween = pivot.get_meta("vertical_action_tween")
	nod.custom_step(0.05)
	var nod_height: float = pivot.position.y
	stage.play_action("char_runtu", "jump")
	var jump: Tween = pivot.get_meta("vertical_action_tween")
	if not _require(
		nod_height > 0.0 and is_equal_approx(pivot.position.y, nod_height) and not nod.is_valid(),
		"Scripted vertical actions should start at the current height and replace the previous action."
	):
		return
	jump.custom_step(0.12)
	if not _require(is_equal_approx(pivot.position.y, -26.0), "A scripted jump should still move the portrait."):
		return
	if not _check_portrait_layout(stage):
		return
	prefs["fps_limit"] = 0
	player.settings_modal.prefs_changed.emit(prefs, "fps_limit")
	if not _require(Engine.max_fps == 75, "Automatic mode should respect the original cap."):
		return
	prefs["fps_limit"] = 60
	player.settings_modal.prefs_changed.emit(prefs, "fps_limit")
	player._on_exit_pressed()
	if not _require(Engine.max_fps == 75, "Leaving playback should restore the original cap."):
		return
	print("DIALOGUE_REVEAL_AND_FPS_OK")
	UITheme.shutdown()
	quit()
