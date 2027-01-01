extends SceneTree

const Player = preload("res://scripts/stage/interactive_player.gd")
const Save = preload("res://scripts/save_system.gd")
const Settings = preload("res://scripts/stage/vn_settings_modal.gd")
var failures := 0


func _initialize() -> void:
	_run.call_deferred()


func _check(ok: bool, message: String) -> void:
	if not ok:
		failures += 1
		push_error(message)


func _check_ambience(player: Node, runner: Node) -> void:
	var scene: Dictionary = player.pkg.scenes.sc_0001
	var first := {"type":"narration", "id":"intro", "text":"第一场。"}
	var second := {"type":"narration", "id":"finale", "text":"第二场。"}
	var amb := {"type":"command", "id":"amb", "command":"ambient", "asset":"amb.test"}
	var stop := {"type":"command", "id":"stop", "command":"ambient", "action":"stop"}
	var row := {"kind":"ambient", "file":"test.ogg"}
	player.pkg.assets_by_id[amb.asset] = row
	scene.blocks = [amb, first, stop, second]
	player._load_scene("sc_0001")
	player.save_to_slot("ambient", null, true)
	player._finish_typing()
	player.step_forward()
	_check(player.audio.current_ambient == "", "Stop the ambient track for this page")
	player.save_to_slot("quiet", null, true)
	player.step_backward()
	_check(player.audio.current_ambient == amb.asset, "Recover the previous audio state")
	player.load_from_slot("quiet")
	_check(player.audio.current_ambient == "", "Do not leak sound into a silent page")
	player.load_from_slot("ambient")
	_check(player.audio.current_ambient == amb.asset, "Restore audio together with the stage")
	scene.blocks = [second]
	player._load_scene("sc_0001")
	_check(player.audio.current_ambient == "", "No prior explicit audio in a new scene")
	player._apply_atmosphere_at(scene, [amb, first, stop, second], 1, {})
	_check(player.audio.current_ambient == amb.asset, "Old save replays only earlier ambient cues")
	runner.audio_director.bind_package(null, player.pkg)
	runner._execute_block("sc_0001", amb)
	_check(runner.current_ambient == amb.asset, "Audio cue in headless replay")
	row.resolver = "placeholder"
	player._exec_command(amb)
	runner._execute_block("sc_0001", amb)
	_check(player.audio.current_ambient == "" and runner.current_ambient == "", "Ignore placeholder ambience")
	var music := {"type":"command", "command":"music", "asset":"score.intro"}
	player.pkg.assets_by_id[music.asset] = {"kind":"bgm", "file":"intro.ogg"}
	runner._execute_block("sc_0001", music)
	_check(runner.current_bgm == music.asset, "Replay music without opening the decoder")
	player.pkg.assets_by_id["score.pending"] = {"kind":"bgm", "file":"cue.wav", "resolver":"placeholder"}
	for missing in ["score.pending", "score.absent"]:
		runner._execute_block("sc_0001", {"type":"command", "command":"music", "asset":missing})
		_check(runner.current_bgm == music.asset, "Unavailable cue preserves prior music")
	runner._execute_block("sc_0001", {"type":"command", "command":"music", "action":"stop"})
	_check(runner.current_bgm == "", "Stop clears the replay track")


func _check_optional_art(player: Node, runner: Node) -> void:
	var canvas: Node = player.stage_canvas
	var assets: Dictionary = player.pkg.assets_by_id
	var backdrop: Dictionary = assets.values().filter(func(a: Dictionary) -> bool: return a.get("kind") == "background").front()
	var bg := {"type":"command", "command":"background", "asset":backdrop.id}
	var cg := {"type":"command", "command":"background", "asset":"cg.test", "extensions":{"n2s.event_cg":true}}
	var item := {"type":"command", "command":"item_popup", "asset":"item.test"}
	runner.package_data = player.pkg
	for asset in [cg.asset, item.asset]:
		assets[asset] = {"id":asset, "file":backdrop.file, "resolver":"placeholder"}
	for block in [bg, cg, item]:
		player._exec_command(block)
		runner._execute_block("sc_0001", block)
	_check(runner.current_background == bg.asset and canvas.current_bg_id == bg.asset and not canvas.event_cg_active, "Pending CG preserves the backdrop")
	_check(not player.discovery.unlocked_cgs.has(cg.asset) and not player.discovery.unlocked_items.has(item.asset) and not canvas.is_item_popup_visible(), "No provisional art in the collection")
	var old: Dictionary = canvas.capture_snapshot()
	old.bg_id = cg.asset
	old.event_cg_active = true
	canvas.restore_snapshot(old, [bg, cg], 2)
	_check(canvas.current_bg_id == bg.asset and not canvas.event_cg_active, "Older overlay snapshot returns to the stage")
	for block in [cg, item]:
		assets[block.asset].erase("resolver")
		player._exec_command(block)
		runner._execute_block("sc_0001", block)
	_check(runner.current_background == cg.asset and canvas.event_cg_active and canvas.is_item_popup_visible(), "Available illustrations play on both paths")
	_check(player.discovery.unlocked_cgs.has(cg.asset) and player.discovery.unlocked_items.has(item.asset), "Finished art appears in the collection")
	canvas.finish_motion()
	_check(canvas.item_popup_card.modulate.a == 1.0 and canvas.char_layer.modulate.a == 0.0, "Instantly settle the optional picture layers")
	var first := {"type":"narration", "id":"art_line_a", "text":"编号九。"}
	var next := {"type":"narration", "id":"art_line_b", "text":"编号十。"}
	runner._execute_block("sc_0001", first)
	runner._execute_block("sc_0001", next)
	_check(runner.trace_log[-2].item == item.asset and runner.trace_log[-1].item == null, "Item appears on one trace page")
	player.pkg.scenes.sc_0001.blocks = [bg, item, first, next]
	player._load_scene("sc_0001")
	player.save_to_slot("art", null, true)
	player._finish_typing()
	player.step_forward()
	_check(canvas.capture_snapshot().item.is_empty(), "A fading card does not enter the next snapshot")
	player.step_backward()
	_check(canvas.is_item_popup_visible() and canvas.item_popup_card.modulate.a == 1.0, "Roll back to a settled item")
	canvas.dismiss_item_popup(true)
	player.load_from_slot("art")
	_check(canvas.is_item_popup_visible() and canvas.capture_snapshot().item.asset == item.asset, "Load an illustrated page")
	assets[item.asset].resolver = "placeholder"
	player.load_from_slot("art")
	_check(not canvas.is_item_popup_visible(), "Stale item in a save stays hidden")


func _run() -> void:
	root.size = Vector2i(1280, 720)
	var player := Player.new()
	root.add_child(player)
	player.set_process(false)
	player.settings_modal.prefs.chars_per_sec = 120
	player.settings_modal.prefs.title_cards = "off"
	var pack: String = OS.get_cmdline_user_args()[0]
	if not player.start_package(pack):
		push_error("Package failed to open")
		quit(1)
		return
	var first := {"id":"line_a", "type":"narration", "text":"第一句。"}
	var joined := {"id":"line_b", "type":"narration", "text":"第二句。", "extensions":{"n2s.direction":{"join_previous":"line_a"}}}
	var question := {"id":"spoken", "type":"dialogue", "speaker":"char_shen", "target":"char_su",
		"expression":"angry", "action":"nod", "delivery":"shout", "text":"听到了吗？",
		"extensions":{"n2s.direction":{"focus":"char_su"}}}
	var scene: Dictionary = player.pkg.scenes.sc_0001
	scene.blocks = [
		{"type":"command", "command":"show", "character":"char_shen", "position":"L1", "expression":"neutral"},
		{"type":"command", "command":"show", "character":"char_su", "position":"R1", "expression":"happy"},
		first, joined, question,
		{"id":"tail", "type":"narration", "text":"终。"}
	]
	player.discovery.mark_block_read("sc_0001:line_a")
	player.skip_mode = true
	player.settings_modal.prefs.skip_unread = false
	# A long page cannot be provisionally accepted before first layout.
	_check(not player.dialogue_ui.can_fit_narration("长句".repeat(600)), "Unmeasured text cannot be joined at startup")
	await process_frame
	await process_frame
	player._start_fresh_from_title()
	_check(player.plain_body_text == "第一句。第二句。" and player.queue_idx == 4, "Adjacent narration shares one advance")
	_check(not player.skip_mode and not player.dialogue_ui.is_read_line, "One unread member stops skip")
	_check(player.backlog_entries.size() == 2 and player.backlog_entries[1].block_id == "line_b", "Individual backlog block IDs survive grouping")
	player.save_to_slot("direction", null, true)
	var saved := Save.read_slot(player._pkg_id(), "direction")
	_check(saved.block_id == "line_a", "Save points to the first original block")
	player.step_forward()
	var canvas := player.stage_canvas as StageCanvas
	_check(player.discovery.is_block_read("sc_0001:line_b"), "Advancing commits every visible block")
	_check(canvas._last_focused_cid == "char_su" and canvas._camera_focus_cid == "char_su", "Reaction is focused on the listener")
	_check(canvas.stage_state.char_shen.expression == "angry" and canvas.stage_state.char_su.expression == "happy", "Reaction preserves independent expressions")
	_check(player.backlog_entries.back().speaker == player.pkg.characters_by_id.char_shen.display_name, "Speaker credit survives a listener shot")
	player.step_backward()
	_check(player.plain_body_text == "第一句。第二句。" and player.backlog_entries.size() == 2, "Rollback restores the complete page once")
	player.step_forward()
	player.load_from_slot("direction")
	_check(player.dialogue_ui.is_read_line and player.plain_body_text == "第一句。第二句。" and player.backlog_entries.size() == 2, "Save/restore keeps page and log")
	var hidden_move := {"id":"wing", "type":"command","command":"move","character":"char_su","to_position":"SL"}
	player._exec_command(hidden_move)
	canvas.finish_motion()
	_check(not canvas.slots_by_char.char_su.visible, "A wide sprite must not leak from a wing")
	var wing_snapshot := canvas.capture_snapshot()
	canvas.restore_snapshot(wing_snapshot)
	_check(not canvas.slots_by_char.char_su.visible, "Restore keeps a waiting actor out of frame")
	player.step_forward()
	_check(canvas._camera_focus_cid == "char_shen", "Off-stage listener falls back to speaker")
	_check(player.plain_body_text == question.text, "The full shout stays in the dialogue box")
	for label in canvas.find_children("*", "Label", true, false):
		_check(not label.is_visible_in_tree() or not label.text.contains(question.text), "The stage must not repeat the dialogue")

	scene.blocks.insert(3, {"type":"narration", "id":"mod_line", "text":"插入。"})
	player._load_scene("sc_0001")
	_check(player.plain_body_text == "第一句。", "Inserted mod block splits page")
	player.step_forward()
	_check(player.plain_body_text == "插入。", "Mod narration retains its own turn")
	player.step_forward()
	_check(player.plain_body_text == "第二句。", "Continuation does not attach to the inserted line")
	scene.blocks.remove_at(3)
	joined.condition = "unseen_flag"
	player._load_scene("sc_0001")
	player.step_forward()
	_check(player.plain_body_text == "听到了吗？", "A hidden continuation cannot leak text")
	joined.erase("condition")
	player.pkg.voice_map = {"sc_0001:line_b":"separate_voice.ogg"}
	player._load_scene("sc_0001")
	_check(player.plain_body_text == "第一句。", "Per-block voice binding splits the page")
	player.pkg.voice_map.clear()

	var runner := StoryRunner.new()
	root.add_child(runner)
	for b in scene.blocks.slice(0, 5):
		runner._execute_block("sc_0001", b)
	var trace: Dictionary = runner.trace_log.back()
	_check(trace.speaker == "char_shen" and trace.focus == "char_su" and trace.mood_bubble == "sparkle", "Headless and visible focus agree")
	runner._execute_block("sc_0001", hidden_move)
	var aside := {"type":"dialogue", "id":"aside","speaker":"char_su", "expression":"happy","text":"还能听清吗？"}
	runner._execute_block("sc_0001", aside)
	trace = runner.trace_log.back()
	_check(trace.speaker == "char_su" and trace.focus == "" and trace.mood_bubble == null and not trace.visible_characters.has("char_su"), "A waiting speaker has no visible effects")
	for wing in ["SL","SR","offscreen_left","offscreen_right"]:
		canvas.show_or_update_character("char_su", wing, "happy", "", "left", false, "", "cut", 0, true)
		_check(not canvas.slots_by_char.char_su.visible, "Hide off-stage source at " + wing)
		player._exec_command({"command":"move","character":"char_su","to_position":"L1"})
		canvas.finish_motion()
		_check(canvas.slots_by_char.char_su.visible and canvas.stage_state.char_su.anonymous, "Moving into frame retains the identity mask")
	_check_optional_art(player, runner)
	_check_ambience(player, runner)
	var portrait := TextureRect.new()
	portrait.texture = GradientTexture2D.new()
	portrait.texture.set_meta("portrait_facing", "left")
	player.stage_canvas._face(portrait, true, false)
	_check(not portrait.flip_h, "Left-facing source is already looking left")
	player.stage_canvas._face(portrait, false, false)
	_check(portrait.flip_h, "Left-facing source must flip when looking right")
	portrait.free()
	runner.free()

	var route := {"id":"inspect", "text":"查看", "blocks":[first, joined]}
	scene.blocks = [
		{"id":"fork", "type":"choice", "options":[route]},
		{"id":"after", "type":"narration", "text":"返回主线。"},
	]
	player._load_scene("sc_0001")
	player._on_choice_index(0)
	player.save_to_slot("inline_page", null, true)
	_check(Save.read_slot(player._pkg_id(), "inline_page").get("inline_resume", {}).get("choice_id") == "fork", "Inline saves remember the originating choice")
	player.step_forward()
	player.load_from_slot("inline_page")
	_check(player.plain_body_text == "第一句。第二句。", "Inline grouped save reopens the original page")
	player.step_forward()
	_check(player.plain_body_text == "返回主线。" and player.variables.has("inspect"), "Restored inline route gathers onto the common story")
	player._finish_typing()
	_check_stage_fx(player)
	_check_density(player)
	_check_word_performance(player)
	_check_stage_pauses(player)
	_check_sentence_join(player)
	for soft in [true, false]:
		player.settings_modal.prefs.reduce_effects = soft
		player._apply_prefs(player.settings_modal.prefs, "reduce_effects")
		_check(UITheme.reduce_motion == soft and player.effects.reduce_effects == soft, "Apply the actual protection preference")
		_check_group_motion(player)
	_check_entrances(player)
	_check_reading_tracks(player)
	_check_identity(player)
	_check_continuity(player)
	await _check_dialogue_height(player)
	await _check_dialogue_layout(player.dialogue_ui)
	root.size = Vector2i(960, 540)
	player.settings_modal.prefs.ui_scale = 1.4
	player.settings_modal.prefs.line_spacing = 24
	player.apply_stage_theme({"layout": {"name_plate_style": "inline"}})
	await _check_dialogue_layout(player.dialogue_ui)
	player.body_rtl.size = Vector2(24, 22)
	_check(not player.dialogue_ui.can_fit_narration("无法在这一行全部显示。"), "Narrow reading layouts split pages")
	player.free()
	if failures == 0:
		print("SCENE_DIRECTION_OK")
	UITheme.shutdown()
	quit(1 if failures else 0)


func _check_reading_tracks(player: Control) -> void:
	var path: String = get_script().resource_path.get_base_dir().path_join("fixtures/reading_tracks.json")
	var lines: Array = JSON.parse_string(FileAccess.get_file_as_string(path))
	player.pkg.scenes.sc_0001.blocks = lines
	player.settings_modal.prefs.chars_per_sec = 120
	player.settings_modal.set_package_track("stage_brief")
	player._load_scene("sc_0001")
	player.step_forward()
	_check(not player.dialogue_ui.visible and is_equal_approx(player._brief_remaining, 0.85), "Default track holds a silent beat")
	player._process(0.4)
	var preferred: String = player.settings_modal._saved_track
	player.hud_dock._buttons.compare.pressed.emit()
	_check(player.hud_dock._buttons.compare.accessibility_name == "返回", "HUD offers a one-step return")
	_check(player.settings_modal._saved_track == preferred, "Comparison never edits the persistent track")
	player._toggle_reading_track(true)
	_check(not player.dialogue_ui.visible and player.queue_idx == 2, "Return to the same beat")
	player._toggle_reading_track(true)
	_check(player.dialogue_ui.visible and player.plain_body_text == lines[1].text, "Immediate access to the exact source")
	player._process(1.0)
	_check(player.queue_idx == 2 and player._brief_remaining < 0, "No stale timer on the original")
	player._toggle_reading_track()
	_check(player.plain_body_text == lines[1].text, "Condensed keeps narration")
	player._toggle_reading_track()
	player._process(0.86)
	_check(player.plain_body_text == "一年后。预算耗尽。" and player.queue_idx == 4, "A group consumes all its source blocks")
	player.save_to_slot("tracks", null, true)
	var history_count: int = player.backlog_entries.size()
	player._toggle_reading_track(true)
	_check(player.plain_body_text == lines[2].text + lines[3].text and player.queue_idx == 4, "Compare without advancing")
	player.hud_dock._buttons.compare.pressed.emit()
	_check(player.backlog_entries.size() == history_count and player.plain_body_text == "一年后。预算耗尽。", "Return without duplicating entries")
	player._toggle_reading_track(true)
	player.step_forward()
	_check(player.plain_body_text == "助手说：“我来。”" and player._performance.cues[0].end == 7, "Literal cue follows the restored lead")
	player.settings_modal.set_reading_track("stage_brief")
	player.step_forward()
	_check(player.plain_body_text == lines[5].text, "A stale silent annotation cannot erase an edit")
	player.step_backward()
	player.step_backward()
	player.step_backward()
	_check(player.queue_idx == 1 and player.plain_body_text == lines[0].text, "Rollback skips automatic beats")
	player.step_forward()
	player.step_forward()
	player._toggle_reading_track(true)
	player.step_backward()
	_check(player.queue_idx == 2 and player.plain_body_text == lines[1].text, "Original can revisit the same beat")
	player.settings_modal.set_reading_track("stage_brief")
	player.load_from_slot("tracks")
	_check(player.queue_idx == 4 and player.plain_body_text == "一年后。预算耗尽。", "Restore a group only once")
	player.settings_modal.set_reading_track("faithful")
	player._toggle_reading_track(true)
	_check(player.settings_modal.prefs.reading_track == "stage_condensed", "Faithful readers can compare the stage")
	player._toggle_reading_track(true)
	_check(player.settings_modal.prefs.reading_track == "faithful", "Return to the user's original preference")
	player._load_scene("sc_0001")
	player.step_forward()
	player.step_forward()
	_check(player.queue_idx == 4 and player.plain_body_text == lines[2].text + lines[3].text, "Original opens the entire source group")
	player.settings_modal.set_reading_track("stage_brief")
	_check(player.plain_body_text == "一年后。预算耗尽。", "Switch to a single summary")
	player.step_forward()
	_check(player.queue_idx == 5 and player.plain_body_text == lines[4].text, "No dangling empty beat")
	player.step_backward()
	_check(player.queue_idx == 4 and player.plain_body_text == "一年后。预算耗尽。", "One step back to the same group")
	var voices: Dictionary = player.pkg.get("voice_map", {})
	player.pkg.voice_map = {"details": "narration"}
	player.queue_idx = 3
	var split: Array = player._read_page(lines[2], 2)
	_check(player.queue_idx == 3 and split.size() == 1 and player._display_block_text(split[0]) == lines[2].text, "Never consume a voice anchor")
	player.pkg.voice_map = voices
	player.queue_idx = 4
	var middle: Array = player._read_page(lines[3], 3)
	_check(player._display_block_text(middle[0]) == lines[3].text and lines[3].extensions.has("n2s.brief"), "A direct seek preserves text and source data")
	player.settings_modal.set_reading_track("stage_condensed")


func _check_density(player: Control) -> void:
	var scene: Dictionary = player.pkg.scenes.sc_0001
	var prefs: Dictionary = player.settings_modal.prefs
	var previous: String = prefs.stage_density
	_check(not prefs.interjections and not prefs.type_sfx, "Reading starts with quiet defaults")
	_check("[wave" not in VNStyle.format_dramatic_bbcode("心声", "thought", "", ""), "Thoughts stay still")
	_check("[shake" not in VNStyle.format_dramatic_bbcode("很长的台词也应该读得清楚。", "dialogue", "angry", "shout"), "Long lines stay still")
	scene.blocks = [
		{"type":"command", "command":"show", "character":"char_su", "position":"R1"},
		{"id":"smile", "type":"dialogue", "speaker":"char_su", "expression":"happy", "text":"早。"},
		{"id":"repeat", "type":"dialogue", "speaker":"char_su", "expression":"happy", "text":"早啊。"},
		{"id":"surprise", "type":"dialogue", "speaker":"char_su", "expression":"surprised", "text":"是你？"},
	]
	for mode in ["restrained", "standard", "rich"]:
		prefs.stage_density = mode
		player._apply_prefs(prefs, "stage_density")
		player._load_scene("sc_0001")
		var canvas: StageCanvas = player.stage_canvas
		_check(canvas.head_bubble.visible == (mode != "restrained"), "Only restrained hides a mild smile")
		player._finish_typing()
		player.step_forward()
		_check(canvas.head_bubble.visible == (mode == "rich"), "Repeated smile follows density")
		_check(player.plain_body_text == "早啊。" and canvas.stage_state.char_su.expression == "happy", "Density preserves prose and face")
		player._finish_typing()
		player.step_forward()
		_check(canvas.head_bubble.visible, "A new strong emotion is always visible")
		player._finish_typing()
	prefs.stage_density = previous
	player._apply_prefs(prefs, "stage_density")


func _check_stage_fx(player: Control) -> void:
	var canvas: StageCanvas = player.stage_canvas
	var scene: Dictionary = player.pkg.scenes.sc_0001
	scene.blocks = [
		{"type":"effect", "effect":"meteor", "action":"start"},
		{"id":"night", "type":"narration", "text":"流星划过。"},
		{"type":"effect", "effect":"meteor", "action":"stop"},
		{"id":"dawn", "type":"narration", "text":"天亮了。"},
	]
	player._load_scene("sc_0001")
	player.save_to_slot("meteor", null, true)
	player.step_forward()
	_check(not canvas.capture_snapshot().persistent_effects.has("meteor"), "Stop removes ambient FX")
	player.step_backward()
	_check(canvas.capture_snapshot().persistent_effects.has("meteor"), "Rollback restores ambient FX")
	player.step_forward()
	player.load_from_slot("meteor")
	_check(canvas.capture_snapshot().persistent_effects.has("meteor"), "Loading restores ambient FX")
	scene.blocks = scene.blocks.slice(3)
	player._load_scene("sc_0001")
	_check(not canvas.capture_snapshot().persistent_effects.has("meteor"), "Ambient FX end with the scene")
	_check(player.effects.clamp_params("meteor", {"duration":45}).duration == 45, "Long ambient duration survives playback")


func _check_identity(player: Control) -> void:
	var shared: Dictionary = player.pkg.characters_by_id.char_su.asset_ids
	var guest := {"id":"char_guest", "asset_ids":{"happy":shared.happy}}
	player.pkg.characters_by_id[guest.id] = guest
	var resolve := func(variant: String) -> Texture2D:
		return player.loader.resolve_portrait_texture(player.pkg, guest.id, "happy", variant, true)
	_check(resolve.call("default") != null, "An anonymous guest can use an explicitly shared portrait")
	_check(resolve.call("later") == null, "Shared artwork still respects the exact costume")
	guest.asset_ids = {"sad":shared.happy}
	_check(resolve.call("default") == null, "A mismatched expression slot cannot borrow a portrait")
	guest.asset_ids = {"happy":shared.happy}
	var original: String = shared.happy
	shared.erase("happy")
	_check(resolve.call("default") == null, "A one-sided link is not shared artwork")
	shared.happy = original
	player.pkg.characters_by_id.erase(guest.id)
	var cid := "char_su"
	var person: Dictionary = player.pkg.characters_by_id[cid]
	person.first_named_segment_id = "p_000003.s02"
	person.default_anonymous_label = "灰衣人"
	player.discovery.met_characters.erase(cid)
	var show := {"type":"command", "command":"show", "character":cid, "position":"L1"}
	var line := {"id":"intro", "type":"dialogue", "speaker":cid, "text":"我是" + person.display_name + "。",
		"source_refs":[{"segment":person.first_named_segment_id, "match":"exact"}]}
	var next := {"id":"known", "type":"dialogue", "speaker":cid, "text":"进去吧。",
		"source_refs":[{"segment":"p_000003.s04", "match":"exact"}]}
	player.pkg.scenes.sc_0001.blocks = [
		{"id":"opening", "type":"narration", "text":"天亮了。", "source_refs":[{"segment":"p_000003.s01", "match":"exact"}]},
		show.merged({"extensions":{"n2s.anonymous":true}}), line, show, next
	]
	player.settings_modal.prefs.skip_unread = true
	player.skip_mode = true
	player._load_scene("sc_0001")
	player.step_forward()
	var canvas: StageCanvas = player.stage_canvas
	_check(canvas.slots_by_char[cid].visible and not player.discovery.met_characters[cid].named, "Anonymous show preserves the mask")
	_check(player.backlog_entries.back().speaker == "灰衣人", "Self-introduction starts anonymously")
	_check(canvas.slots_by_char[cid].get_node("BreathPivot/Sprite").texture != null, "Unnamed actor has a portrait")
	player.save_to_slot("intro", null, true)
	player.step_forward()
	_check(canvas.slots_by_char[cid].visible and player.character_name_visible(cid), "Advancing releases portrait and name")
	_check(player.backlog_entries.back().speaker == person.display_name and player.discovery.met_characters[cid].named, "Named after skipping")
	var full := {"description":"后期小传", "group":"后期阵营", "aliases":["后期别名"], "extensions":{
		"n2s.profiles":[{"through":"p_000003.s02", "description":"早期小传"}],
		"n2s.profile_complete_at":"p_000010.s01"}}
	var profile: Dictionary = player.codex_modal._current_profile(full, player._past_source)
	_check(profile.description == "早期小传" and not profile.group and not profile.aliases, "Only completed profiles may be visible")
	_check(full.description == "后期小传", "The codex never mutates the complete profile")
	player.step_backward()
	_check(not player.codex_modal._current_profile(full, player._past_source).description, "Rewind hides the later profile")
	_check(not player.character_name_visible(cid) and canvas.slots_by_char[cid].visible, "Rewind keeps the unnamed actor visible")
	player.step_backward()
	player._open_codex()
	for item in player.codex_modal._entries:
		if item.cid == cid:
			_check(not item.named, "Persistent discovery cannot spoil an earlier offstage page")
	player.codex_modal.close()
	player.load_from_slot("intro")
	_check(not player.character_name_visible(cid) and player.backlog_entries.back().speaker == "灰衣人", "Restored disclosure boundary")
	player.skip_mode = false
	player._finish_typing()


func _check_continuity(player: Control) -> void:
	var scene: Dictionary = player.pkg.scenes.sc_0001
	var show := {"type":"command", "command":"show", "character":"char_su", "position":"R1"}
	scene.source_span = {"from":"p_000007"}
	scene.blocks = [show, {"type":"command", "command":"show", "character":"char_shen", "position":"L1"},
		{"id":"prior", "type":"narration", "text":"一人留在原地。"}]
	player._load_scene("sc_0001")
	var canvas: StageCanvas = player.stage_canvas
	var prior: Control = canvas.slots_by_char.char_su
	scene.blocks = [show.merged({"extensions":{"n2s.continues_from":"p_000007"}}),
		{"id":"following", "type":"narration", "text":"灯光落在她身上。"}]
	player._load_scene("sc_0001")
	_check(canvas.slots_by_char.char_su == prior and not canvas.stage_state.has("char_shen"), "Only continuing actors retain their portraits")
	player._finish_typing()


func _check_group_motion(player: Control) -> void:
	var canvas: StageCanvas = player.stage_canvas
	player.pkg.scenes.sc_0001.blocks = [
		{"type":"command", "command":"show", "character":"char_su", "position":"R1"},
		{"type":"command", "command":"show", "character":"char_shen", "position":"L1"},
		{"id":"before_move", "type":"narration", "text":"他让开了路。"},
		{"type":"command", "command":"move", "character":"char_su", "to_position":"M", "transition":{"type":"slide","duration":0.6}},
		{"type":"command", "command":"hide", "character":"char_shen", "transition":{"type":"fade","duration":0.4}},
		{"id":"after_move", "type":"narration", "text":"只剩她一人。"}]
	player._load_scene("sc_0001")
	player._finish_typing()
	var leaving: Control = canvas.slots_by_char.char_shen
	var leaving_pivot: Control = leaving.get_node("BreathPivot")
	var reduced := UITheme.reduce_motion
	canvas.play_action("char_shen", "tremble", false, "strong")
	canvas.apply_visual_effect("screen_shake", "trigger", {}, reduced)
	canvas.apply_visual_effect("camera_push", "trigger", {}, reduced)
	_check(leaving_pivot.has_meta("shake_tween") != reduced and (canvas._camera_push_remaining > 0) != reduced, "Motion protection only suppresses optional impulses")
	if not reduced:
		var tremble: Tween = leaving_pivot.get_meta("shake_tween")
		tremble.custom_step(0.04)
		_check(absf(leaving_pivot.position.x) > 1.0, "Strong micro-gesture runs normally")
		canvas.set_reduced_effects(true)
		_check(is_zero_approx(leaving_pivot.position.x) and canvas._shake_offset == Vector2.ZERO and canvas._camera_push_remaining == 0, "Changing protection cancels active impulses")
		canvas.set_reduced_effects(false)
	player.step_forward()
	var move: Tween = canvas._move_tweens.get("char_su")
	if move != null:
		move.custom_step(0.2)
	var middle: float = canvas.slots_by_char.char_su.position.x
	_check(canvas._slot_target_pos("M").x < middle and middle < canvas._slot_target_pos("R1").x, "Move has an intermediate frame")
	player._process(0.2)
	_check(player.dialogue_ui.visible and player.plain_body_text == "他让开了路。", "Ordinary movement holds the page and dialogue")
	player.step_forward()
	_check(not leaving.visible and canvas.slots_by_char.char_su.position.is_equal_approx(canvas._slot_target_pos("M")) and player.plain_body_text == "只剩她一人。", "Skip finishes both ordinary tweens before advancing")
	player._finish_typing()
	var pair := [{"id":"start_pair", "type":"narration", "text":"两人一同进来。"}]
	for cid in ["char_shen", "char_su"]:
		var ms := 800 if cid == "char_su" else 400
		pair.append({"id":"in_"+cid, "type":"command", "command":"show", "character":cid, "position":"L1" if cid == "char_shen" else "R1",
			"extensions":{"n2s.anonymous":true, "n2s.entrance":{"origin":"left", "arc":true, "steps":[{"progress":1.0, "duration_ms":ms}]}}})
	pair.append({"type":"narration", "id":"stand_pair", "text":"两人站定。"})
	pair.append({"type":"command", "command":"move", "character":"char_shen", "to_position":"R1", "facing":"left", "duration":0.8})
	pair.append({"type":"command", "command":"move", "character":"char_su", "to_position":"L1", "facing":"right", "duration":0.8})
	pair.append({"type":"narration", "id":"pass_pair", "text":"两人错身。"})
	for cid in ["char_shen", "char_su"]:
		pair.append({"id":"out_"+cid, "type":"command", "command":"hide", "character":cid,
			"extensions":{"n2s.exit":{"destination":"left", "steps":[{"progress":1.0, "duration_ms":700}]}}})
	pair.append({"type":"narration", "id":"end_pair", "text":"屋里空了。"})
	player.pkg.scenes.sc_0001.blocks = pair
	player._load_scene("sc_0001")
	player._finish_typing()
	player.step_forward()
	_check(player._routes.size() == 2 and player.dialogue_ui.visible, "Both anonymous arrivals start without hiding dialogue")
	var entrant: Control = canvas.slots_by_char.char_shen
	var partner: Control = canvas.slots_by_char.char_su
	var start := entrant.position
	var target := canvas._slot_target_pos("L1")
	var gap := canvas._slot_target_pos("R1").x - target.x
	_check(is_equal_approx(partner.position.x - start.x, gap), "Spacing starts outside the shared door")
	player._process(0.2)
	_check(start.x < entrant.position.x and entrant.position.x < target.x, "Arrival moves across frames")
	_check(is_equal_approx(entrant.position.y, target.y) == UITheme.reduce_motion, "Protection removes the arc only")
	player._process(0.3)
	_check(player._routes.size() == 1 and canvas.slots_by_char.char_shen.position.is_equal_approx(canvas._slot_target_pos("L1")), "Shorter route finishes first")
	player.save_to_slot("in_pair", null, true)
	player.step_forward()
	_check(player.plain_body_text == "两人站定。", "Skip settles remaining route once")
	player._finish_typing()
	player.step_forward()
	for cid in ["char_shen", "char_su"]:
		canvas._move_tweens[cid].custom_step(0.4)
	_check(entrant.scale.x < partner.scale.x and entrant.get_index() < partner.get_index(), "One actor passes behind the other")
	player.step_forward()
	_check(player.plain_body_text == "两人错身。" and entrant.scale == Vector2.ONE and partner.scale == Vector2.ONE, "Skipping restores depth")
	var runner := StoryRunner.new()
	root.add_child(runner)
	for block in pair.slice(0, 7):
		runner._execute_block("sc_0001", block)
	for cid in ["char_shen", "char_su"]:
		var state: Dictionary = runner.on_stage[cid]
		_check(canvas.slots_by_char[cid].position.is_equal_approx(canvas._slot_target_pos(state.position)) and canvas.stage_state[cid].facing == state.facing, "Swap agrees with headless replay")
	runner.free()
	player._finish_typing()
	player.step_forward()
	_check(player._routes.size() == 2 and player.dialogue_ui.visible, "Both departures start together")
	player._process(0.35)
	_check(is_equal_approx(entrant.position.x - partner.position.x, gap), "Same-side departure keeps the gap")
	_check(entrant.visible and start.x < entrant.position.x and entrant.position.x < target.x, "Departure moves across frames")
	player.save_to_slot("out_pair", null, true)
	player._process(0.45)
	_check(canvas.stage_state.is_empty() and player.plain_body_text == "屋里空了。", "Both departures complete")
	player.load_from_slot("in_pair")
	_check(player.plain_body_text == "两人站定。" and canvas.stage_state.size() == 2 and player._routes.is_empty(), "Restoring a group starts at the next line")
	player.load_from_slot("out_pair")
	_check(player.plain_body_text == "屋里空了。" and canvas.stage_state.is_empty(), "Do not resurrect either departing actor")
	var point := {"x":0.43, "depth":0.7}
	var track := [
		{"type":"command", "command":"show", "character":"char_su", "position":"L1", "facing":"right", "transition":{"type":"cut"}},
		{"type":"narration", "id":"near", "text":"她停在左侧。"},
		{"type":"command", "command":"move", "character":"char_su", "to_position":"L1", "duration":0.8, "extensions":{"n2s.position":point}},
		{"type":"narration", "id":"far", "text":"她退入后排。"},
	]
	player.pkg.scenes.sc_0001.blocks = track
	player._load_scene("sc_0001")
	player._finish_typing()
	player.step_forward()
	var walker: Control = canvas.slots_by_char.char_su
	canvas._move_tweens.char_su.custom_step(0.4)
	var end := canvas._slot_target_pos("L1", 0.0, point)
	_check(target.x < walker.position.x and walker.position.x < end.x and is_equal_approx(walker.position.y, target.y), "Depth changes scale without lifting a portrait off the bottom edge")
	_check(walker.scale.x < 1.0 and walker.scale.x > 0.846 and player.dialogue_ui.visible, "Depth interpolates during the move")
	player.step_forward()
	var replay := StoryRunner.new()
	root.add_child(replay)
	for block in track:
		replay._execute_block("sc_0001", block)
	var final: Dictionary = replay.on_stage.char_su
	_check(is_equal_approx(final.slot_x, point.x) and is_equal_approx(final.scale, walker.scale.x) and walker.position.is_equal_approx(end), "Skip agrees with replay depth and x")
	replay.free()
	var saved := canvas.capture_snapshot()
	player.step_backward()
	_check(canvas.slots_by_char.char_su.position.is_equal_approx(target) and canvas.slots_by_char.char_su.scale == Vector2.ONE, "Rollback restores foreground")
	canvas.restore_snapshot(saved)
	walker = canvas.slots_by_char.char_su
	_check(walker.position.is_equal_approx(end) and is_equal_approx(walker.scale.x, 0.846), "Load restores continuous pose")
	var sprite: TextureRect = walker.get_node("BreathPivot/Sprite")
	var was_left := sprite.flip_h
	canvas.play_action("char_su", "turn_away")
	if not UITheme.reduce_motion:
		var turn: Tween = sprite.get_meta("turn")
		turn.custom_step(0.08)
		_check(sprite.scale.x < 1.0 and sprite.flip_h == was_left, "Turn eases through an intermediate pose")
	canvas.finish_motion()
	_check(sprite.flip_h != was_left and sprite.scale == Vector2.ONE, "Skipped turn settles once")
	var pivot: Control = walker.get_node("BreathPivot")
	canvas.play_action("char_su", "look")
	if UITheme.reduce_motion:
		_check(not pivot.has_meta("look_tween"), "No gaze gesture in reduced motion")
	else:
		var look: Tween = pivot.get_meta("look_tween")
		look.custom_step(0.26)
		_check(pivot.rotation < 0.0 and is_zero_approx(pivot.position.x), "Look leans toward the gaze without horizontal jitter")
		canvas.finish_motion()
		_check(is_zero_approx(pivot.rotation), "Skip settles the gaze")


func _check_entrances(player: Control) -> void:
	var canvas: StageCanvas = player.stage_canvas
	for origin in ["left", "right", "top", "bottom"]:
		var motion := {"origin":origin, "arc": origin == "left", "steps":[
			{"progress":0.5, "duration_ms":400, "easing":"ease_in", "facing":"left"},
			{"progress":0.5, "duration_ms":200, "facing":"right"},
			{"progress":1.0, "duration_ms":400, "facing":"left"}]}
		player.pkg.scenes.sc_0001.blocks = [
			{"id":"empty", "type":"narration", "text":"风起。"},
			{"type":"command", "command":"show", "character":"char_su", "position":"M",
			 "facing":"left", "extensions":{"n2s.entrance":motion}},
			{"id":"arrived", "type":"narration", "text":"门关上了。"},
			{"type":"command", "command":"hide", "character":"char_su",
			 "extensions":{"n2s.exit":{"destination":origin, "arc":motion.arc, "steps":motion.steps}}},
			{"id":"empty_again", "type":"narration", "text":"脚步远了。"}]
		player._load_scene("sc_0001")
		player._finish_typing()
		player.step_forward()
		var node: Control = canvas.slots_by_char.char_su
		var dst := canvas._slot_target_pos("M")
		var start := node.position
		match origin:
			"left": _check(start.x < dst.x, "Left entry")
			"right": _check(start.x > dst.x, "Right entry")
			"top": _check(start.y < dst.y, "Top entry")
			"bottom": _check(start.y > dst.y, "Bottom entry")
		player._process(0.2)
		var axis := 0 if origin in ["left", "right"] else 1
		var halfway := (node.position[axis] - start[axis]) / (dst[axis] - start[axis])
		_check(halfway > 0.0 and halfway < 0.25, "Ease in and brake to the following hold")
		if motion.arc:
			_check(node.position.y < dst.y, "Horizontal arc rises")
		player._process(0.25)
		var mid := node.position
		var sprite: TextureRect = node.get_node("BreathPivot/Sprite")
		var mid_flip := sprite.flip_h
		player._process(0.10)
		_check(node.position.is_equal_approx(mid), "Actor holds midway")
		if origin in ["left", "right"]:
			player.step_forward()
		else:
			player._process(0.50)
		_check(node.position.is_equal_approx(dst) and sprite.flip_h != mid_flip, "Settle position and facing")
		_check(player.plain_body_text == "门关上了。" and player._routes.is_empty(), "Resume exactly once")
		player._finish_typing()
		player.step_forward()
		player._process(0.45)
		var away: float = (node.position[axis] - dst[axis]) / (start[axis] - dst[axis])
		_check(is_equal_approx(away, 0.5), "Departure reaches its authored midpoint " + origin)
		if motion.arc:
			_check(node.position.y < dst.y, "Departing arc rises")
		if origin in ["left", "right"]:
			player.step_forward()
		else:
			player._process(0.60)
		_check(not node.visible and not canvas.stage_state.has("char_su") and not canvas.slots_by_char.has("char_su"), "Departure removes the portrait")
		_check(player.plain_body_text == "脚步远了。" and player._routes.is_empty(), "Resume after departure")
	player._exec_command({"command":"show", "character":"char_su", "position":"M"})
	var steps := [{"progress":0.7, "duration_ms":1200}, {"progress":1.0, "duration_ms":800}]
	for arrival in [null, "pass", "slow", "stop"]:
		if arrival != null:
			steps[0]["arrival"] = arrival
		var expected := 0.45652
		if arrival == "slow":
			expected = 0.1875
		elif arrival == "stop":
			expected = 0.0
		var points := _sample_progress(canvas, steps, [1198, 1200, 1202])
		_check(is_equal_approx(points[1], 0.7), "Reaches authored waypoint")
		_check(absf((points[1] - points[0]) * 500 - expected) < 0.007 and absf((points[2] - points[1]) * 500 - expected) < 0.007, "Speed on both sides of " + str(arrival))
	var held := _sample_progress(canvas, [{"progress":0.5, "duration_ms":1200, "arrival":"pass"},
		{"progress":0.5, "duration_ms":800}, {"progress":1.0, "duration_ms":1000}], [1198, 1200, 1600, 2000, 2020])
	_check(absf(held[0] - held[1]) < 0.00002 and held[1] == held[2] and held[2] == held[3] and held[4] > held[3], "Hold and resume after 800 ms")
	var midpoint_by_easing := {"ease_in":0.4375, "linear":0.5, "ease_out":0.5625}
	for easing in midpoint_by_easing:
		var middle := _sample_progress(canvas, [{"progress":1.0/3, "duration_ms":600},
			{"progress":2.0/3, "duration_ms":600, "easing":easing}, {"progress":1.0, "duration_ms":600}], [598, 600, 602, 900])
		_check(absf((middle[1] - middle[0]) * 500 - 5.0/9) < 0.009 and absf((middle[2] - middle[1]) * 500 - 5.0/9) < 0.009, "Interior easing preserves join speed")
		var fraction: float = midpoint_by_easing[easing]
		_check(absf(middle[3] - (1.0 + fraction)/3) < 0.0001, "Interior easing " + str(easing))


func _sample_progress(canvas: StageCanvas, steps: Array, times: Array) -> Array[float]:
	var motion := {"origin":"right", "steps":steps}
	var node: Control = canvas.slots_by_char.char_su
	canvas.draw_entrance("char_su", motion, 0, false)
	var start := node.position.x
	var dst := canvas._slot_target_pos("M").x
	var positions: Array[float] = []
	for ms in times:
		canvas.draw_entrance("char_su", motion, ms, false)
		positions.append((node.position.x - start) / (dst - start))
	return positions


func _check_stage_pauses(player: Control) -> void:
	player.quick_fix = func(_change: Dictionary) -> String: return ""
	player._current_page_blocks.assign([{"type":"dialogue", "speaker":"char_su", "text":"现在。", "source_refs":[{"segment":"p_000001.s01"}]}])
	player._waiting_advance = true
	var key := InputEventKey.new()
	key.keycode = KEY_E
	key.pressed = true
	player._unhandled_input(key)
	_check(is_instance_valid(player._fix_dialog) and player._fix_dialog.visible, "E opens current line")
	if is_instance_valid(player._fix_dialog):
		var speaker: OptionButton = player._fix_dialog.body.find_children("*", "OptionButton", true, false).back()
		_check(speaker.get_item_text(0).ends_with("暂不确认"), "Quick fix can explicitly leave identity unresolved")
		_check(range(speaker.item_count).any(func(i): return speaker.get_item_text(i).ends_with("改为心声")), "Quick fix distinguishes internal speech")
		player._fix_dialog.free()
	var submitted: Array[Dictionary] = []
	player.quick_fix = func(change: Dictionary) -> String:
		submitted.append(change)
		return "probe"
	player._current_page_blocks.assign([
		{"id":"t1", "type":"narration", "text":"同一行。", "source_refs":[{"segment":"p_000001.s01","char_start":0}]},
		{"id":"t2", "type":"narration", "text":"同一行。", "source_refs":[{"segment":"p_000001.s01","char_start":4}]},
	])
	player._unhandled_input(key)
	var dialog: UIModal = player._fix_dialog
	var menus := dialog.body.find_children("*", "OptionButton", true, false)
	_check(menus.size() == 2, "Joined page offers a separate source selector")
	if menus.size() == 2:
		menus[0].select(1)
		menus[0].item_selected.emit(1)
		var change_index: int = menus[1].item_count - 2
		menus[1].select(change_index)
		menus[1].item_selected.emit(change_index)
		dialog.footer.get_child(0).pressed.emit()
		_check(submitted.size() == 1 and submitted[0].op == "set_scene_beat" and submitted[0].value.get("at_char") == 4, "E edits the selected occurrence")
	dialog.free()
	player.quick_fix = Callable()
	player.history_stack.clear()
	player.pkg.scenes.sc_0001.blocks = [
		{"id":"previous","type":"narration","text":"他等了很久。"},
		{"id":"fix_me","type":"narration","text":"终于。"},
	]
	player._load_scene("sc_0001")
	player._finish_typing()
	player.step_forward()
	player._finish_typing()
	var fixed: Dictionary = player.pkg.duplicate(true)
	fixed.scenes.sc_0001.blocks[1].text = "她终于来了。"
	player._refresh_fixed_line(fixed, "p_000002.s01", "fix_me")
	_check(player.plain_body_text == "她终于来了。", "Quick fix refreshes the edited page")
	player.step_backward()
	_check(player.plain_body_text == "他等了很久。", "Quick fix preserves the prior page")
	player._finish_typing()
	player.step_forward()
	_check(player.plain_body_text == "她终于来了。", "Forward navigation keeps the revision")
	var sample := ProceduralAudio.interjection("surprised", "少女")
	_check(sample != null and sample.get_length() > 0.2, "offline reaction")
	_check(ProceduralAudio.interjection("neutral", "") == null, "no neutral reaction")
	player.audio._set_duck(-5.0)
	_check(is_equal_approx(player.audio._duck_db, -5.0), "voice ducks music")
	player.audio._set_duck(0.0)
	var pause := {"type": "command", "command": "wait", "duration": 0.45}
	player.pkg.scenes.sc_0001.blocks = [
		{"type":"command", "command":"show", "character":"char_su", "position":"R1", "facing":"right"},
		{"id": "scenery", "type": "narration", "text": "窗外下着雨。"},
		{"type":"command", "command":"act", "character":"char_su", "action":"turn_away", "extensions":{"n2s.stage_pause":0.45}},
		{"id": "arrival", "type": "narration", "text": "门开了。"}, pause,
		{"id": "after", "type": "narration", "text": "他回过头。"}, pause,
		{"id": "end", "type": "narration", "text": "雨停了。"}
	]
	player._load_scene("sc_0001")
	player._finish_typing()
	player.step_forward()
	_check(player._stage_pause_remaining > 0, "wait holds the next line")
	_check(not player.dialogue_ui.visible and player.stage_canvas.stage_state.char_su.facing == "left", "silent reaction holds final facing")
	player._process(0.46)
	_check(player.plain_body_text == "门开了。", "elapsed wait resumes reading")
	_check(player.dialogue_ui.visible, "dialogue returns after silent reaction")
	player._finish_typing()
	player.step_forward()
	player.step_forward()
	_check(player.plain_body_text == "他回过头。", "click cancels wait")
	player._finish_typing()
	player.skip_mode = true
	player.step_forward()
	_check(player._stage_pause_remaining == 0 and player.plain_body_text == "雨停了。", "skip bypasses wait")
	player.skip_mode = false


func _check_sentence_join(player: Control) -> void:
	var scene: Dictionary = player.pkg.scenes.sc_0001
	var canvas: StageCanvas = player.stage_canvas
	var left := {"type":"narration", "id":"prefix", "actor":"char_su", "text":"星环“🪐”",
		"source_refs":[{"segment":"p_001001.s01", "match":"exact"}]}
	var flash := {"type":"effect", "id":"spark", "effect":"flash", "action":"trigger", "extensions":{"n2s.stage_pause":0.24}}
	var enter := {"type":"command", "id":"visitor", "command":"show", "character":"char_shen", "position":"L1"}
	var middle := {"type":"narration", "id":"parenthesis", "actor":"char_shen", "text":"（遥远的光）",
		"source_refs":[{"segment":"p_001001.s02", "match":"exact"}],
		"extensions":{"n2s.direction":{
			"sentence_join":{"previous":"prefix", "after_chars":5, "commands":["spark","visitor"]},
			"performances":[{"actor":"char_su", "after_text":"遥远", "steps":[
				{"expression":"happy", "hold_ms":350}, {"expression":"sad"}]}]}}}
	var leave := {"type":"command", "id":"gone", "command":"hide", "character":"char_shen",
		"extensions":{"n2s.exit":{"destination":"left", "steps":[{"progress":1.0, "duration_ms":400}]}}}
	var right := {"type":"narration", "id":"suffix", "actor":"char_su", "text":"消失了。",
		"source_refs":[{"segment":"p_001001.s03", "match":"exact"}],
		"extensions":{"n2s.direction":{"sentence_join":{"previous":"parenthesis", "after_chars":6, "commands":["gone"]}}}}
	var whole: String = left.text + middle.text + right.text
	scene.blocks = [
		{"type":"command", "command":"show", "character":"char_su", "position":"R1", "expression":"serious"},
		left, flash, enter, middle, leave, right, {"id":"next", "type":"dialogue", "speaker":"char_su", "text":"嗯？"}]
	player.settings_modal.prefs.chars_per_sec = 30
	player.history_stack.clear()
	player._load_scene("sc_0001")
	_check(player.queue_idx == 2 and not canvas.stage_state.has("char_shen"), "No commands before the first word boundary")
	player._typing_tween.custom_step(0.2)
	_check(player.queue_idx == 3 and player._stage_pause_remaining > 0 and player.plain_body_text == left.text, "The effect holds at the Unicode boundary")
	player._process(0.25)
	_check(player.plain_body_text == left.text + middle.text and player.body_rtl.visible_characters == 5, "Continue with prefix still visible")
	_check(canvas._last_focused_cid == "char_shen" and canvas.stage_state.has("char_shen"), "Second actor enters at the seam")
	player._reveal_typed_chars(7)
	_check(canvas.stage_state.char_su.expression == "serious", "Do not count the prefix toward a local cue")
	player._reveal_typed_chars(8)
	player._finish_typing(false)
	_check(canvas.stage_state.char_su.expression == "happy" and player.queue_idx == 5, "A running reaction keeps its hold")
	player._process(0.36)
	_check(canvas.stage_state.char_su.expression == "sad" and player._routes.has("char_shen"), "Exit starts only after the reaction")
	player.save_to_slot("seam", null, true)
	_check(Save.read_slot(player._pkg_id(), "seam").block_id == left.id, "Save during the exit reopens the sentence")
	player._process(0.41)
	player._finish_typing()
	_check(player.plain_body_text == whole and player.body_rtl.get_parsed_text() == whole and not canvas.stage_state.has("char_shen"), "One visible sentence after exit")
	_check(player.history_stack.size() == 1 and player.backlog_entries[-2].block_id == middle.id and player.backlog_entries.back().block_id == right.id, "One rollback point, original backlog IDs")
	_check(not player._past_source("p_001001.s01"), "Interleaved commands cannot advance the disclosure boundary")
	player.save_to_slot("seam_done", null, true)
	_check(Save.read_slot(player._pkg_id(), "seam_done").block_id == left.id, "Save after the exit reopens the sentence")
	player.step_forward()
	_check(player.plain_body_text == "嗯？" and player.discovery.is_block_read("sc_0001:parenthesis"), "One advance commits all three blocks")
	player.step_backward()
	_check(player.plain_body_text == whole and player.queue_idx == 7 and canvas.stage_state.char_su.expression == "sad", "Rollback settles the restored sentence once")
	player.load_from_slot("seam")
	_check(player.queue_idx == 7 and canvas.stage_state.char_su.expression == "sad" and not canvas.stage_state.has("char_shen"), "Load settles without repeating the exit")
	player._load_scene("sc_0001")
	player._finish_typing(false)
	player.step_forward()
	_check(player.plain_body_text == whole and player._stage_pause_remaining == 0 and not canvas.stage_state.has("char_shen"), "Click during the pause settles to the same page")
	player.settings_modal.prefs.chars_per_sec = 120
	for invalid in [flash.merged({"action":"start"}, true), flash.merged({"condition":"missing"}), flash.merged({"id":"modded"}, true)]:
		scene.blocks[2] = invalid
		player._load_scene("sc_0001")
		_check(player.queue_idx == 2 and not player._sentence_continues, "Conditional, persistent or replaced effects interrupt the join")
	scene.blocks[2] = flash
	player.pkg.voice_map = {"sc_0001:parenthesis":"voice.ogg"}
	player._load_scene("sc_0001")
	_check(player.queue_idx == 2 and not player._sentence_continues, "A voiced continuation keeps its own turn")
	player.pkg.voice_map.clear()
	left.text += "！"
	player._load_scene("sc_0001")
	_check(player.queue_idx == 2 and not player._sentence_continues, "A stale character offset interrupts the join")
	var first := {"id":"inside_a", "type":"narration", "actor":"char_su", "text":"天际"}
	var last := {"id":"inside_b", "type":"narration", "actor":"char_shen", "text":"已亮。",
		"extensions":{"n2s.direction":{"sentence_join":{"previous":first.id, "after_chars":2, "commands":[]}}}}
	var change := {"id":"turn", "type":"command", "command":"expression", "character":"char_shen", "expression":"sad"}
	var tail: Dictionary = last.duplicate(true)
	tail.extensions["n2s.direction"].sentence_join.commands = [change.id]
	scene.blocks = [enter, first, change, tail, {"id":"after", "type":"dialogue", "speaker":"char_su", "text":"走吧。"}]
	for skipping in [false, true]:
		player.settings_modal.prefs.chars_per_sec = 30 if skipping else Settings.INSTANT_TEXT_CPS
		player.settings_modal.prefs.skip_unread = skipping
		player.skip_mode = skipping
		var log_size: int = player.backlog_entries.size()
		player._load_scene("sc_0001")
		_check(player.queue_idx == 4 and not player._sentence_continues and player._typing_tween == null, "Instant and skip drain exactly one sentence synchronously")
		_check(player.body_rtl.visible_characters == -1 and player.body_rtl.get_parsed_text() == first.text + tail.text, "The complete sentence is visible without a frame or click")
		_check(canvas.stage_state.char_shen.expression == "sad" and player.backlog_entries.size() == log_size + 2, "Instant continuation applies the command and logs each fragment once")
	player.skip_mode = false
	player.settings_modal.prefs.skip_unread = false
	player.settings_modal.prefs.chars_per_sec = Settings.INSTANT_TEXT_CPS
	scene.blocks = [{"id":"fork_b", "type":"choice", "options":[{"id":"wait", "text":"等候", "blocks":[first, last]}]},
		{"id":"return", "type":"narration", "text":"天色如洗。"}]
	player._load_scene("sc_0001")
	player.discovery.mark_block_read("sc_0001:inside_a")
	player.skip_mode = true
	player._on_choice_index(0)
	_check(not player.skip_mode and player.plain_body_text == first.text + last.text, "An unread continuation interrupts skip inside the option")
	player.save_to_slot("inside", null, true)
	player.step_forward()
	player.load_from_slot("inside")
	_check(player.plain_body_text == first.text + last.text, "An inline save reopens both parts")
	player.step_forward()
	_check(player.plain_body_text == "天色如洗。", "The joined option returns to the main queue once")


func _check_word_performance(player: Control) -> void:
	var fixture: String = get_script().resource_path.get_base_dir().path_join("fixtures/word_performance.json")
	var line: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(fixture))
	var scene: Dictionary = player.pkg.scenes.sc_0001
	scene.blocks = [
		{"type":"command", "command":"show", "character":"char_shen", "position":"L1"},
		{"type":"command", "command":"show", "character":"char_su", "position":"R1", "facing":"right", "expression":"serious"},
		line, {"type":"narration", "id":"tail", "text":"酒上来了。"},
	]
	player.settings_modal.prefs.chars_per_sec = 45
	player._load_scene("sc_0001")
	var listener: Dictionary = player.stage_canvas.stage_state.char_su
	player._reveal_typed_chars(8)
	_check(listener.expression == "serious", "First occurrence and partial last word do not trigger")
	player._reveal_typed_chars(9)
	_check(listener.expression == "happy" and player.stage_canvas._last_focused_cid == "char_shen", "Last character triggers listener only")
	player._finish_typing()
	player._process(0.349)
	_check(listener.expression == "happy", "First hold lasts 350ms")
	player._process(0.001)
	_check(listener.expression == "neutral", "Listener falls silent with no more characters")
	player.save_to_slot("mid_reaction", null, true)
	player.auto_mode = true
	player._auto_remaining = 0.0
	player._process(0.649)
	_check(listener.expression == "neutral" and player.plain_body_text == line.text, "Auto waits for the last step")
	player.auto_mode = false
	player._process(0.001)
	_check(listener.expression == "happy" and listener.facing == "left", "Second smile at 1000ms")
	player.step_forward()
	_check(player.plain_body_text == "酒上来了。" and listener.expression == "happy", "Next page inherits final pose")
	player.load_from_slot("mid_reaction")
	listener = player.stage_canvas.stage_state.char_su
	_check(listener.expression == "happy" and listener.facing == "left" and player._performance.running.is_empty(), "Restore resolves every hold once")
	player._load_scene("sc_0001")
	listener = player.stage_canvas.stage_state.char_su
	player.step_forward()
	_check(listener.expression == "happy" and listener.facing == "left", "Reveal-all settles the last anchor once")
	player.step_forward()
	player._process(2)
	_check(listener.expression == "happy" and listener.facing == "left", "Leaving early settles turns exactly once")
	player.step_backward()
	_check(player.stage_canvas.stage_state.char_su.facing == "left", "Rollback restores the completed reaction")
	player.settings_modal.prefs.chars_per_sec = 22.5
	player._load_scene("sc_0001")
	listener = player.stage_canvas.stage_state.char_su
	player._typing_tween.custom_step(0.39)
	_check(listener.expression == "serious", "Half-speed text has not reached the last word")
	player._typing_tween.custom_step(0.02)
	_check(listener.expression == "happy", "The real typing tween crosses the anchor")
	player._process(0.35)
	_check(listener.expression == "neutral", "Halving typing speed preserves the hold")
	var runner := StoryRunner.new()
	root.add_child(runner)
	for block in scene.blocks:
		runner._execute_block("sc_0001", block)
	_check(runner.on_stage.char_su.expression == "happy" and runner.on_stage.char_su.facing == "left", "Headless replay agrees")
	runner.free()
	var thought: Dictionary = line.duplicate(true)
	thought.type = "thought"
	thought.text = "[🍶]你账上"
	thought.extensions["n2s.direction"].performances[0].erase("occurrence")
	scene.blocks[2] = thought
	player._load_scene("sc_0001")
	listener = player.stage_canvas.stage_state.char_su
	_check(player.body_rtl.get_parsed_text() == "（[🍶]你账上）", "Literal BBCode and thought decoration")
	player._reveal_typed_chars(6)
	_check(listener.expression == "serious", "The thought prefix is not source text")
	player._reveal_typed_chars(7)
	_check(listener.expression == "happy", "Thought anchor ends after the displayed word")
	player._finish_typing()


func _check_dialogue_height(player: Control) -> void:
	var ui: UIDialogue = player.dialogue_ui
	var slider: UISlider = player.settings_modal._slider_refs["dialogue_height"]
	var text := ui.body.text
	ui.body.visible_characters = 2
	slider.value = slider.min_value
	await process_frame
	await process_frame
	var compact := ui.panel.get_rect()
	var body_height := ui.body.size.y
	slider.value = slider.max_value
	await process_frame
	await process_frame
	var expanded := ui.panel.get_rect()
	_check(expanded.size.y > compact.size.y and ui.body.size.y > body_height, "The height slider resizes the current reading area")
	_check(is_equal_approx(expanded.end.y, compact.end.y), "Dialogue grows upward from a fixed bottom edge")
	slider.value = slider.min_value
	await process_frame
	await process_frame
	_check(ui.panel.get_rect().is_equal_approx(compact), "The slider can shrink the dialogue again")
	_check(ui.body.text == text and ui.body.visible_characters == 2, "Resizing preserves the current line and reveal progress")
	ui.body.visible_characters = -1


func _check_dialogue_layout(ui: UIDialogue) -> void:
	ui.present("dialogue", "老师", Color.WHITE)
	ui.set_text("早。")
	await process_frame
	await process_frame
	var bounds := ui.panel.get_global_rect()
	var body_bounds := ui.body.get_global_rect()
	var bar := ui.body.get_v_scroll_bar()
	for sample in [
		["dialogue", "陌生的成年女性", "“希望我们能好好相处，共同努力，同赴高考。”"],
		["narration", "", "雨点慢慢敲着窗户。".repeat(60)],
		["thought", "老师 · 心声", "晚安。\n明天见。"],
	]:
		ui.present(sample[0], sample[1], Color.WHITE)
		ui.set_read_state(sample[0] == "thought")
		ui.set_text(sample[2])
		var stable := true
		for frame in range(3):
			ui.body.visible_characters = 1 if frame == 0 else -1
			await process_frame
			stable = stable and ui.panel.get_global_rect().is_equal_approx(bounds) and ui.body.get_global_rect().is_equal_approx(body_bounds)
		_check(stable, "Dialogue bounds changed on " + sample[0])
		_check(is_zero_approx(bar.value), "Each line must open at the top")
		if sample[0] == "narration":
			var wheel := InputEventMouseButton.new()
			wheel.position = body_bounds.get_center()
			wheel.button_index = MOUSE_BUTTON_WHEEL_DOWN
			wheel.pressed = true
			root.push_input(wheel, true)
			_check(bar.is_visible_in_tree() and bar.value > 0, "Overflowing narration must remain scrollable")
		if sample[0] == "thought":
			_check(ui.body.get_content_height() <= ui.body.size.y, "Compact dialogue must fit two full lines even with large text")
