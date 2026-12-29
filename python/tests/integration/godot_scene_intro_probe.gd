extends SceneTree

const Player = preload("res://scripts/stage/interactive_player.gd")
var failures := 0


func _initialize() -> void:
	_run.call_deferred()


func _check(ok: bool, message: String) -> void:
	if not ok:
		failures += 1
		push_error(message)


func _run() -> void:
	var player := Player.new()
	root.add_child(player)
	player.set_process(false)
	var settings := player.settings_modal as VNSettingsModal
	settings.set_process(false)
	var pack := OS.get_cmdline_user_args()[0]
	var isolated := OS.get_user_data_dir().begins_with(pack.get_base_dir().replace("\\", "/") + "/")
	if isolated:
		_check(settings.prefs.title_cards == "off" and settings.prefs.background_transitions, "Fresh player defaults")
	settings._title_cards_seg.select(0, true)
	settings._toggle_refs.background_transitions.select(0, true)
	settings.prefs.chars_per_sec = 120
	if not player.start_package(pack):
		push_error("Sample package failed to open")
		quit(1)
		return
	player._start_fresh_from_title()
	_check(player.body_rtl.get_parsed_text() == "# 第一章 夜渡", "Original Markdown heading should remain readable inline")
	_check(not player.chapter_card.visible and not player.center_narration.visible and not player.location_card.visible, "Cards off at a chapter/act boundary")
	settings._title_cards_seg.select(1, true)
	_check(player.center_narration.visible and player.backlog_entries.size() == 1, "Switching modes should relayout the current heading once")
	player.step_forward()
	_check(player.plain_body_text == "船靠岸了。", "One advance after the source heading should reach the story")
	player.step_forward()
	_check(player.curr_scene_id == "sc_0002" and player.location_card.visible and not player.chapter_card.visible, "Chapter-only mode should go straight into the next act")
	var stage := player.stage_canvas as StageCanvas
	_check(stage.bg_front.material is ShaderMaterial, "A new background should use its scripted wipe")
	settings._toggle_refs.background_transitions.select(1, true)
	_check(stage.bg_front.material == null and is_equal_approx(stage.bg_front.modulate.a, 1.0), "Turning off a running wipe should finish on the target art")
	player.quick_save()

	settings._title_cards_seg.select(2, true)
	player.step_forward()
	_check(player.choice_panel.visible, "The branch should be available after the act's opening line")
	player._on_choice_index(0)
	_check(player.curr_scene_id == "sc_0003" and player.center_overlay.text == "第二章 晨钟", "Cross-chapter link should reach the next original heading")
	_check(player.center_narration.visible and not player.chapter_card.visible and not player.location_card.visible, "The source heading takes the entire boundary")
	settings._title_cards_seg.select(0, true)
	player.step_forward()
	_check(player.center_narration.visible and player.center_overlay.text == "三年后……", "An authored time jump keeps its center layout with cards off")
	player.step_backward()
	_check(player.body_rtl.get_parsed_text() == "第二章 晨钟" and not player.chapter_card.visible, "Rollback should restore the original heading inline")

	settings._title_cards_seg.select(1, true)
	player.step_forward()
	player.step_forward()
	_check(player.chapter_card.visible and player.chapter_card._title.text == "尾声" and not player.chapter_card._act.visible, "A chapter with metadata only gets one chapter card")
	_check(not player.location_card.visible and not player.center_narration.visible, "Other entry overlays must stay hidden")
	player.step_backward()
	_check(player.plain_body_text == "三年后……" and not player.chapter_card.visible, "Backing out of a card should return to the last presented line")
	player.step_forward()
	player.save_to_slot("during_intro", null, true)
	player.load_from_slot("during_intro")
	_check(not player.chapter_card.visible and player.plain_body_text == "最后一班船离开了码头。", "Loading during a card should resume at the first line")
	player.quick_load()
	_check(player.curr_scene_id == "sc_0002" and not player.chapter_card.visible, "Loading an earlier act should bypass its intro")

	settings._title_cards_seg.select(2, true)
	settings._toggle_refs.background_transitions.select(0, true)
	player._load_scene("sc_0002", 0, true)
	_check(player.chapter_card.visible and player.chapter_card._act.visible and stage.bg_front.material == null, "Act card alone with the destination background ready")
	var log_count := player.backlog_entries.size()
	player.auto_mode = true
	player._process(10.0)
	_check(player.chapter_card.visible and player.backlog_entries.size() == log_count, "Auto must not read the first line behind a card")
	await create_timer(2.8).timeout
	_check(player.plain_body_text == "桥边有人等候。" and player.backlog_entries.size() == log_count + 1, "Dismissing the act card should present its first line exactly once")
	player.auto_mode = false
	player.skip_mode = true
	player._load_scene("sc_0002", 0, true)
	_check(not player.chapter_card.visible and not player.location_card.visible and stage.bg_front.material == null, "Fast-forward should bypass entry presentation")
	player.skip_mode = false
	var epitaph := "那一夜，北境最后一座烽台熄灭，山下万家灯火却一直亮到了天明。"
	player.pkg.scenes.sc_0002.blocks = [
		{"id":"opening", "type":"narration", "text":"风雪交加，寒光一闪！"},
		{"id":"epitaph", "type":"narration", "text":epitaph, "layout":"center"},
		{"id":"return", "type":"narration", "text":"门开了！", "layout":"default"},
		{"id":"tail", "type":"narration", "text":"雪停了。", "extensions":{"n2s.direction":{"join_previous":"return"}}},
	]
	root.size = Vector2i(960, 540)
	player._load_scene("sc_0002")
	await process_frame
	await process_frame
	_check(not player.center_narration.visible and player.dialogue_ui.visible, "Dramatic words and exclamations must stay inline")
	settings.prefs.chars_per_sec = 20
	player.center_narration.apply_reading_scale(1.4)
	player.step_forward()
	await process_frame
	await process_frame
	var center := player.center_narration
	_check(center.visible and center.color.a == 1.0 and center.size == player.stage_viewport.size, "Narration must cover the stage")
	_check(not player.hud_dock.is_visible_in_tree() and not player.location_card.visible, "No controls or location caption behind the text")
	_check(center.label.text == epitaph and center.label.get_line_count() > 1 and center.label.get_visible_line_count() == center.label.get_line_count(), "The entire passage fits on the small stage")
	_check(player._auto_remaining >= settings.prefs.auto_delay + epitaph.length() / 20.0, "Auto gives the whole passage time to be read")
	player._toggle_hide_ui()
	_check(not center.is_visible_in_tree(), "Hiding the reading UI reveals the stage")
	player._toggle_hide_ui()
	var click := InputEventMouseButton.new()
	click.position = center.label.get_global_rect().get_center()
	click.button_index = MOUSE_BUTTON_LEFT
	click.pressed = true
	root.push_input(click, true)
	click.pressed = false
	root.push_input(click, true)
	_check(not center.visible and player.hud_dock.is_visible_in_tree() and player.plain_body_text == "门开了！雪停了。", "One click restores the stage and the next complete reading page")
	player.step_backward()
	_check(center.visible and player.plain_body_text == epitaph and player.backlog_entries.back().text == epitaph, "Rewind restores the passage")

	if isolated:
		settings._toggle_refs.background_transitions.select(1, true)
		settings.close()
		var reloaded := VNSettingsModal.new()
		_check(reloaded.prefs.title_cards == "scene" and not reloaded.prefs.background_transitions, "Both preferences should survive reopening")
		reloaded.free()
		settings._reset_defaults()
		_check(settings._title_cards_seg.current_index == 0 and settings.prefs.background_transitions, "Reset should restore reading defaults")
	player.free()
	_check(not UITheme.sfx_hook.is_valid(), "The stage sound callback must expire with the player")
	if failures == 0:
		print("SCENE_INTRO_OK")
	UITheme.shutdown()
	quit(1 if failures else 0)
