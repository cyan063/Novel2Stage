extends SceneTree

const Player = preload("res://scripts/stage/interactive_player.gd")


func _initialize() -> void:
	_run.call_deferred()


func _run() -> void:
	var args := OS.get_cmdline_user_args()
	var player := Player.new()
	root.add_child(player)
	player.set_process(false)
	player.settings_modal.prefs.title_cards = "off"
	player.settings_modal.prefs.chars_per_sec = 120
	if not player.start_package(args[0]):
		quit(1)
		return
	await process_frame
	await process_frame
	player._start_fresh_from_title()
	var trace := FileAccess.open(args[1], FileAccess.WRITE)
	var canvas: StageCanvas = player.stage_canvas
	var blocks: Array = player.pkg.scenes[player.curr_scene_id].blocks
	var pending := blocks.filter(func(b): return b.type == "dialogue")
	# The CLI trace lists visible IDs only. Capture slots as the runner emits each line.
	var positions := {}
	var runner := StoryRunner.new()
	root.add_child(runner)
	runner.trace_emitted.connect(func(e):
		if e.get("type") == "dialogue":
			positions[e.block_id] = {}
			for cid in e.visible_characters:
				positions[e.block_id][cid] = runner.on_stage[cid].position
	)
	runner.run_package(player.pkg)
	runner.free()
	for step in range(blocks.size() * 2):
		await process_frame
		if (not player.backlog_entries.is_empty()
				and player.backlog_entries.back().block_id == pending[0].id):
			await process_frame
			var actors := {}
			for tween in canvas._move_tweens.values():
				if tween.is_valid():
					tween.custom_step(1.0)
			for node in canvas.char_layer.get_children():
				var sprite: TextureRect = node.get_node("BreathPivot/Sprite")
				if sprite.is_visible_in_tree() and node.modulate.a > 0 and sprite.texture != null:
					var cid: String = canvas.slots_by_char.find_key(node)
					var slot: String = canvas.stage_state[cid].position
					if not node.position.is_equal_approx(canvas._slot_target_pos(slot)):
						push_error("Unexpected position for " + cid + " at " + pending[0].id)
						quit(1)
						return
					actors[cid] = slot
			var block_id: String = pending.pop_front().id
			if positions[block_id] != actors:
				push_error("Headless slots differ from canvas at " + block_id)
				quit(1)
				return
			trace.store_line(JSON.stringify([block_id, actors]))
			if pending.is_empty():
				break
		player.step_forward()
	trace.close()
	quit(0 if pending.is_empty() else 1)
