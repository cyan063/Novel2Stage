extends SceneTree
## Exercise the player's save button and real line restore, without a Studio HTTP server.

const Player = preload("res://scripts/stage/interactive_player.gd")
var folder: String
var edited: Dictionary
var t0: int
var saved: int


func _initialize() -> void:
	_run.call_deferred()


func _apply(change: Dictionary) -> String:
	if (change.op != edited.payload.op or change.value != edited.payload.value
			or change.anchor.segment != edited.payload.anchor.segment):
		push_error("Unexpected override payload")
		quit(3)
		return "Unexpected override"
	# Publish the complete payload before the Python worker opens it.
	var temp := FileAccess.open(folder.path_join("request.tmp"), FileAccess.WRITE)
	temp.store_string(JSON.stringify(change))
	temp.close()
	DirAccess.rename_absolute(folder.path_join("request.tmp"), folder.path_join("request.json"))
	while not FileAccess.file_exists(folder.path_join("done")):
		await process_frame
	saved = Time.get_ticks_usec()
	return ""


func _run() -> void:
	root.size = Vector2i(1280, 720)
	folder = OS.get_cmdline_user_args()[0]
	edited = JSON.parse_string(FileAccess.get_file_as_string(folder.get_base_dir().path_join("change.json")))
	var player := Player.new()
	root.add_child(player)
	player.set_process(false)
	player.settings_modal.prefs.title_cards = "off"
	player.quick_fix = _apply
	if not player.start_package(folder.path_join("story.n2s/build/story.storypack"), edited.scene, true, {}, true):
		push_error("Initial load failed")
		quit(2)
		return
	await process_frame
	await process_frame
	for _i in range(player.exec_queue.size() * 3):
		if (player._waiting_advance and not player._current_page_blocks.is_empty()
				and player._current_page_blocks[0].get("id") == edited.block):
			break
		player.step_forward()
	if player._current_page_blocks.is_empty() or player._current_page_blocks[0].get("id") != edited.block:
		push_error("Edited page not found")
		quit(3)
		return
	player._finish_typing()
	var original: String = player._current_page_blocks[0].speaker
	var original_text: String = player.plain_body_text
	var key := InputEventKey.new()
	key.keycode = KEY_E
	key.pressed = true
	player._unhandled_input(key)
	var modal := player._fix_dialog
	if not is_instance_valid(modal):
		push_error("E did not open quick fix")
		quit(4)
		return
	var picker: OptionButton = modal.find_children("*", "OptionButton", true, false)[0]
	var display_name: String = player.pkg.characters_by_id[edited.payload.value].display_name
	for i in picker.item_count:
		if picker.get_item_text(i).ends_with(" · " + display_name):
			picker.select(i)
			picker.item_selected.emit(i)
			break
	var save := modal.footer.get_child(-1) as Button
	if save.disabled or original == edited.payload.value:
		push_error("No speaker change")
		quit(5)
		return
	await process_frame
	t0 = Time.get_ticks_usec()
	save.pressed.emit()
	while not saved:
		await process_frame
	await process_frame
	var refreshed := Time.get_ticks_usec()
	var line: Dictionary = player._current_page_blocks[0]
	if (not player._waiting_advance or player.curr_scene_id != edited.scene
			or line.id != edited.block or line.speaker != edited.payload.value
			or player.plain_body_text != original_text):
		push_error("Stage did not resume on the same line with the revised speaker")
		quit(6)
		return
	if player.backlog_entries.back().speaker != display_name:
		push_error("Backlog did not reflect revision")
		quit(7)
		return
	print("RESUME_OK ", JSON.stringify({
		"seconds": (refreshed - t0) / 1e6,
		"save_seconds": (saved - t0) / 1e6,
		"restore_seconds": (refreshed - saved) / 1e6
	}))
	player.queue_free()
	await process_frame
	UITheme.shutdown()
	quit(0)
