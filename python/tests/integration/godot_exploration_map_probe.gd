extends SceneTree

const Player = preload("res://scripts/stage/interactive_player.gd")
const VisitEditor = preload("res://scripts/workshop/exploration_window_editor.gd")
const MapCanvas = preload("res://scripts/ui/ui_exploration_map.gd")


func _initialize() -> void:
	_run.call_deferred()


func _require(condition: bool, message: String) -> bool:
	if not condition:
		push_error(message)
		UITheme.shutdown()
		quit(1)
	return condition


func _run() -> void:
	var args: PackedStringArray = OS.get_cmdline_user_args()
	root.size = Vector2i(1440, 900)
	var player := Player.new()
	root.add_child(player)
	var host := PluginHost.new()
	root.add_child(host)
	host.scan_local_plugins(args[3])
	host.disabled_addons.erase("exploration_map")
	host.bind_stage_player(player)
	player.plugin_host = host
	if not _require(player.start_package(args[0], args[1], false, {}, true), "Package did not load."):
		return

	if args.has("--followups"):
		await _run_followups(player, args[2])
		return
	if args.has("--free"):
		_run_authored(player, args[1], args[2], args.slice(5))
		return

	var blocks: Array = player.pkg["scenes"][args[1]]["blocks"]
	var index: int = blocks.size() - 1
	if not _require(
		blocks[index]["id"] == "map_fixture_choice" and player.pkg["scenes"][args[1]]["type"] == "branching",
		"Story Mod did not attach a branching choice."
	):
		return
	var panel: Control = player.choice_panel
	player._load_scene(args[1], index)
	var map_view: Control = panel.find_child("MapDestinations", true, false)
	if not _require(map_view != null and map_view.is_visible_in_tree(), "Exploration did not open directly."):
		return
	if args.size() > 4:
		var art: Control = panel.find_child("MapArt", true, false)
		if not _require(
			art != null and art.find_child("Destination1", true, false) != null,
			"Artwork did not load or the destination was not pinned to it."
		):
			return
		var marker: Control = art.find_child("Destination1", true, false)
		var group: Control = marker.get_parent()
		await process_frame
		await process_frame
		var expected: Vector2 = art.size * Vector2(0.24, 0.66)
		var bounds := Rect2(group.global_position - art.global_position, group.size)
		var nearest := expected.clamp(bounds.position, bounds.end)
		if not _require(
			absf(nearest.distance_to(expected) - UITheme.px(14)) <= 2.0
				and Rect2(Vector2.ZERO, art.size).encloses(bounds),
			"The landmark card must leave its geographic point visible and stay inside the map."
		):
			return
		var has_name: bool = false
		for label in marker.find_children("*", "Label", true, false):
			has_name = has_name or label.text == args[4]
		if not _require(
			has_name and not marker.find_children("*", "TextureRect", true, false).is_empty(),
			"The pinned character name and avatar were not rendered."
		):
			return
	panel.find_child("ContinueStory", true, false).pressed.emit()
	if not _require(player.curr_scene_id == args[2], "Continue did not reach the original scene."):
		return

	player._load_scene(args[1], index)
	var point: Button = panel.find_child("Destination1", true, false)
	if not _require(point != null and point.is_visible_in_tree(), "Available destination was not displayed."):
		return
	player.save_to_slot("map-entry", null, true)
	point.pressed.emit()
	if not _require(
		player.curr_scene_id == "sc_map_fixture" and player.variables.get("map_fixture_visited", false),
		"Visiting did not use the original choice execution path."
	):
		return
	player.save_to_slot("map-visit", null, true)
	player.step_backward()
	if not _require(
		player.curr_scene_id == args[1] and not player.variables.has("map_fixture_visited")
		and panel.find_child("MapDestinations", true, false) != null,
		"Rewind did not restore the exploration choice."
	):
		return
	if not _require(
		player.load_from_slot("map-entry") and panel.find_child("MapDestinations", true, false) != null,
		"Reload did not resume at the exploration choice."
	):
		return
	if not _require(
		player.load_from_slot("map-visit") and player.curr_scene_id == "sc_map_fixture",
		"Reload did not resume in the visit."
	):
		return
	player._finish_typing()
	player.step_forward()
	if not _require(player.curr_scene_id == args[2], "Visit did not reconnect to the original scene."):
		return

	player.variables["hide_map_destination"] = true
	player._load_scene(args[1], index)
	if not _require(
		panel.find_child("MapDestinations", true, false) == null and player.choice_panel.buttons().size() == 1,
		"An unavailable visit still opened the map."
	):
		return
	player.variables.erase("hide_map_destination")
	player._load_scene(args[1], index)
	host.disabled_addons["exploration_map"] = true
	host.bind_stage_player(player)
	if not _require(
		panel.find_child("MapDestinations", true, false) == null and player.choice_panel.buttons().size() == 2,
		"Disabling the addon did not fall back to the same ordinary choices."
	):
		return
	player.choice_panel.buttons()[0].pressed.emit()
	if not _require(player.curr_scene_id == args[2], "Fallback did not reconnect to the original scene."):
		return
	player.pkg["scenes"].erase("sc_map_fixture")
	if not _require(
		not player.load_from_slot("map-visit") and player.curr_scene_id == args[2],
		"A save for a disabled story Mod changed the active scene."
	):
		return
	print("EXPLORATION_MAP_OK")
	UITheme.shutdown()
	quit()


func _finish_scene(player: Control) -> void:
	var initial: String = player.curr_scene_id
	for i in range(16):
		if player.curr_scene_id != initial:
			return
		player._finish_typing()
		player.step_forward()


func _find_listing(picker: OptionButton, title: String) -> int:
	for index in range(1, picker.item_count):
		if title in picker.get_item_text(index):
			return index
	return -1


func _check_card_layout(panel: Control) -> bool:
	var visit: Control = panel.find_child("Destination1", true, false)
	var labels := visit.find_children("*", "Label", true, false)
	for label: Label in labels:
		var width := label.get_theme_font("font").get_string_size(label.text,
			HORIZONTAL_ALIGNMENT_LEFT, -1, label.get_theme_font_size("font_size")).x
		if width > label.size.x + 1:
			return false
	var canvas := MapCanvas.new(GradientTexture2D.new(), Vector2(220, 120), true)
	root.add_child(canvas)
	canvas.size = Vector2(220, 120)
	var group := VBoxContainer.new()
	for i in range(6):
		group.add_child(MapCanvas.make_playback_marker("听桨", "visit", func() -> void: pass,
			false, [{"name": "摆渡人"}, {"name": "旅人"}]))
	canvas.add_pin(Vector2(0.99, 0.01), group)
	var last: Control = group.get_child(5)
	last.grab_focus()
	await process_frame
	await process_frame
	var frame := group.get_parent() as ScrollContainer
	var ok := Rect2(Vector2.ZERO, canvas.size).encloses(Rect2(frame.position, frame.size)) \
		and frame.scroll_vertical > 0 and last.find_children("*", "Panel", true, false).size() == 2 \
		and "摆渡人、旅人" in last.accessibility_name
	canvas.queue_free()
	return ok


func _check_visit_editor() -> bool:
	var earlier := {"id": "visit_knot", "label": "看线结", "scene": "第一幕",
		"location_id": "loc_pier", "character_id": "char_liu"}
	var current := {"id": "visit_lamp", "label": "听桨", "dialogue": ["听。"],
		"location_id": "loc_pier", "character_id": "char_liu", "after_visit": "visit_knot"}
	var editor := VisitEditor.new({"before_text": "雨停。", "after_text": "次日。", "after_segment_id": "a",
		"anchor_sha256": "hash", "next_paragraph_id": "b", "earlier_visits": [earlier], "visits": [current]},
		[{"id": "loc_pier", "name": "栈桥"}], [{"id": "char_liu", "display_name": "柳婶"}])
	root.add_child(editor)
	editor.open()
	var payloads: Array = []
	editor.save_requested.connect(func(payload: Dictionary) -> void: payloads.append(payload))
	var row: Dictionary = editor._rows[0]
	var prerequisite: OptionButton = row["prerequisite"]
	var restored: bool = prerequisite.get_selected_metadata() == "visit_knot"
	editor._add.pressed.emit()
	var added: Dictionary = editor._rows[1]
	added["character"].select(1)
	added["location"].select(1)
	added["dialogue"].text = "我听见了。"
	editor._refresh_prerequisites()
	var picker: OptionButton = added["prerequisite"]
	var lead := _find_listing(picker, "听桨")
	if lead > 0:
		picker.select(lead)
		picker.item_selected.emit(lead)
	editor._save.pressed.emit()
	editor.queue_free()
	return restored and payloads.size() == 1 and payloads[0]["visits"][0]["id"] == "visit_lamp" \
		and payloads[0]["visits"][1].get("after_visit") == "visit_lamp"


func _click_at(point: Vector2, button := MOUSE_BUTTON_LEFT) -> void:
	var event := InputEventMouseButton.new()
	event.position = point
	event.button_index = button
	event.pressed = true
	root.push_input(event, true)
	event.pressed = false
	root.push_input(event, true)


func _check_dense_map(player: Control) -> bool:
	var ext: Dictionary = player.pkg.manifest.extensions
	var original: Dictionary = ext.exploration_map
	var anchors := {}
	var options := [{"id": "exit", "allowed": true, "label": "继续"}]
	for i in range(100):
		var key := "site_%d" % i
		anchors[key] = [0.05 + 0.1 * (i % 10), 0.05 + 0.1 * floori(i / 10.0)]
		if i >= 80:
			anchors[key] = [0.95, 0.95]
		player.pkg.locations_by_id[key] = {"display_name": "街巷%d" % i}
		options.append({"id": key, "label": "交谈%d" % i, "allowed": i != 2,
			"completed": i == 1, "extensions": {"location_id": key}})
	ext.exploration_map = {"locations": anchors, "background_asset": original.areas.root.background_asset}
	var addon: Node = player.plugin_host.active_addon_instances["exploration_map"]
	var picks: Array = []
	var view: Control = addon.build_choice_view("exploration_map", {"continue_option_id": "exit"}, options, picks.append)
	root.add_child(view)
	view.size = Vector2(900, 600)
	await process_frame
	await process_frame
	var picker: OptionButton = view.find_child("VisitDirectory", true, false)
	var search: LineEdit = view.find_child("VisitSearch", true, false)
	var art: Control = view.find_child("MapArt", true, false)
	var ok := art != null and art.get_child_count() <= 12 and picker.item_count == 99
	var target: Button = view.find_child("Destination100", true, false)
	ok = ok and not target.visible and view.find_child("Destination3", true, false) == null
	var cluster: Button = target.get_parent().get_node("MapCluster")
	var menu: UIModal = view.get_node("VisitOptions")
	var before := cluster.get_global_rect()
	_click_at(before.get_center())
	await process_frame
	await process_frame
	var bounds := menu.card.get_global_rect()
	ok = ok and menu.is_visible_in_tree() and target.is_visible_in_tree()
	ok = ok and cluster.get_global_rect().is_equal_approx(before)
	ok = ok and bounds.get_center().distance_to(view.get_global_rect().get_center()) < 2.0
	menu._body_scroll.scroll_vertical = 900
	await process_frame
	ok = ok and menu._body_scroll.scroll_vertical > 0 and bounds.encloses(menu._close_btn.get_global_rect())
	_click_at(menu._close_btn.get_global_rect().get_center())
	ok = ok and not menu.visible and cluster.has_focus()
	var other: Button = view.find_child("Destination1", true, false).get_parent().get_node("MapCluster")
	var first_position := other.global_position
	_click_at(other.get_global_rect().get_center())
	await process_frame
	await process_frame
	ok = ok and menu.visible and menu.card.get_global_rect().is_equal_approx(bounds)
	var escape := InputEventKey.new()
	escape.keycode = KEY_ESCAPE
	escape.pressed = true
	root.push_input(escape, true)
	ok = ok and not menu.visible and other.has_focus() and not player.settings_modal.visible
	_click_at(before.get_center())
	await process_frame
	ok = ok and menu.visible and menu._body_scroll.scroll_vertical == 0
	_click_at(Vector2(4, 4))
	ok = ok and not menu.visible and cluster.has_focus()
	_click_at(before.get_center())
	_click_at(bounds.get_center(), MOUSE_BUTTON_RIGHT)
	ok = ok and not menu.visible and cluster.has_focus() and picks.is_empty()
	search.text_changed.emit("街巷99")
	ok = ok and picker.item_count == 2
	search.text_submitted.emit("街巷99")
	target = view.find_child("Destination100", true, false)
	ok = ok and target.is_visible_in_tree() and target.has_focus() and picks.is_empty()
	await process_frame
	await process_frame
	ok = ok and menu._body_scroll.get_global_rect().grow(1).encloses(target.get_global_rect())
	target.pressed.emit()
	ok = ok and picks == [100]
	view.find_child("MapFilter", true, false).item_selected.emit(1)
	ok = ok and view.find_child("Destination2", true, false) == null
	view.find_child("MapFilter", true, false).item_selected.emit(2)
	var done: Button = view.find_child("Destination2", true, false)
	ok = ok and done != null and done.disabled
	view.find_child("MapFilter", true, false).item_selected.emit(0)
	view.free()
	options[1].completed = true
	options[1].allowed = false
	view = addon.build_choice_view("exploration_map", {"continue_option_id": "exit"}, options, picks.append)
	root.add_child(view)
	view.size = Vector2(900, 600)
	await process_frame
	await process_frame
	var survivor := view.find_child("Destination11", true, false).get_parent().get_node("MapCluster") as Button
	if not survivor.global_position.is_equal_approx(first_position):
		push_error("Finishing the first visit moved the cluster from %s to %s." % [first_position, survivor.global_position])
		ok = false
	view.free()
	ext.exploration_map = original
	for key in anchors:
		player.pkg.locations_by_id.erase(key)
	return ok


func _run_followups(player: Control, ending: String) -> void:
	if not _require(await _check_dense_map(player), "Dense map search, filtering or selection failed."):
		return
	if not _require(_check_visit_editor(), "The workshop did not preserve the chosen prerequisites."):
		return
	_finish_scene(player)
	await process_frame
	var panel: Control = player.choice_panel
	var hub: String = player.curr_scene_id
	if not _require(await _check_card_layout(panel), "Map card text, paired portraits or a crowded edge pin failed layout."):
		return
	var picker: OptionButton = panel.find_child("VisitDirectory", true, false)
	if not _require(picker != null and picker.item_count == 3
		and _find_listing(picker, "问起那个线结") == -1, "A locked encounter leaked into the directory."):
		return
	player.save_to_slot("before-thread", null, true)
	panel.find_child("Destination1", true, false).pressed.emit()
	_finish_scene(player)
	picker = panel.find_child("VisitDirectory", true, false)
	var followup := _find_listing(picker, "问起那个线结")
	if not _require(followup > 0 and "柳婶" in picker.get_item_text(followup)
		and "栈桥" in picker.get_item_text(followup), "Directory did not identify the newly available encounter."):
		return
	picker.item_selected.emit(followup)
	var focused: Control = root.gui_get_focus_owner()
	if not _require(player.curr_scene_id == hub and focused != null and focused.name == "Destination3",
		"Locating a visit should navigate and focus it before starting dialogue."):
		return
	focused.pressed.emit()
	if not _require(player.curr_scene_id == "sc_explore_visit_knot_story", "Selected the wrong visit."):
		return
	player.step_backward()
	if not _require(player.curr_scene_id == hub and not player.variables.get("seen_visit_knot_story", false),
		"Rewinding the visit left its follow-up unlocked."):
		return
	panel.find_child("Destination3", true, false).pressed.emit()
	_finish_scene(player)
	panel.find_child("ContinueStory", true, false).pressed.emit()
	_finish_scene(player)
	picker = panel.find_child("VisitDirectory", true, false)
	if not _require(picker != null and picker.item_count == 2 and _find_listing(picker, "把线结转向河面") > 0,
		"Only the followed thread should appear the next morning."):
		return
	if not _require(player.load_from_slot("before-thread"), "Could not load the earlier map save."):
		return
	picker = panel.find_child("VisitDirectory", true, false)
	if not _require(picker.item_count == 3 and _find_listing(picker, "问起那个线结") == -1,
		"The previous save retained future visits."):
		return
	panel.find_child("ContinueStory", true, false).pressed.emit()
	_finish_scene(player)
	if not _require(player.curr_scene_id == ending, "An empty map interrupted the original story."):
		return
	print("EXPLORATION_MAP_OK")
	UITheme.shutdown()
	quit()


func _run_authored(player: Control, map_id: String, next_id: String, areas: PackedStringArray) -> void:
	var child_area: String = areas[0] if not areas.is_empty() else ""
	var panel: Control = player.choice_panel
	var map_view: Control = panel.find_child("ExplorationMap", true, false)
	await process_frame
	if not _require(map_view != null and map_view.size.is_equal_approx(panel.size), "Map did not fill the stage."):
		return
	if not child_area.is_empty():
		if not _require(map_view.find_child("Destination1", true, false) != null, "Exploration did not start in the current location's area."):
			return
		var landmark: Button = map_view.find_child("Place_loc_ferry", true, false)
		var notice: Button = landmark.find_child("MapNotice", true, false)
		if not _require(notice != null and notice.get_theme_stylebox("disabled").bg_color == Color("#B84272"),
			"The landmark notice did not honor the bundled theme."):
			return
		map_view.find_child("MapBack", true, false).pressed.emit()
		var portal_name := "Area_" + child_area
		var portal: Button = map_view.find_child(portal_name, true, false)
		if not _require(portal != null and portal.find_child("MapNotice", true, false) != null, "Immediate ancestor did not advertise a pending visit."):
			return
		map_view.find_child("MapBack", true, false).pressed.emit()
		var district_name := "Area_" + areas[1]
		var district: Button = map_view.find_child(district_name, true, false)
		var quiet: Button = map_view.find_child("Area_" + areas[2], true, false)
		var art: Control = map_view.find_child("MapArt", true, false)
		if not _require(district != null and art.is_ancestor_of(district)
			and district.find_child("MapNotice", true, false) != null, "The root did not advertise a deeply nested visit."):
			return
		if not _require(quiet != null and quiet.disabled and not quiet.pressed.has_connections(),
			"A region without eligible dialogue is clickable."):
			return
		if not _require(map_view.find_child("Destination1", true, false) == null, "Destination leaked into the overview."):
			return
		district.pressed.emit()
		map_view.find_child(portal_name, true, false).pressed.emit()
		if not _require(player.curr_scene_id == map_id, "Opening a submap changed the story scene."):
			return
	var first: Button = map_view.find_child("Destination1", true, false)
	var second: Button = map_view.find_child("Destination2", true, false)
	if not _require(first != null and second != null and first != second, "Expected two independent avatar buttons."):
		return
	if not _require(first.get_parent() == second.get_parent()
		and map_view.find_child("MapArt", true, false).is_ancestor_of(first.get_parent()), "Coincident landmarks did not share a map pin."):
		return
	first.get_parent().get_node("MapCluster").pressed.emit()
	if not _require(first.is_visible_in_tree() and second.is_visible_in_tree(), "The shared pin did not open its visits."):
		return
	first.pressed.emit()
	if not _require(player.curr_scene_id != map_id, "First avatar did not start a visit."):
		return
	player._finish_typing()
	player.step_forward()
	if not _require(player.curr_scene_id == map_id, "First visit did not return to the map."):
		return
	map_view = panel.find_child("ExplorationMap", true, false)
	first = map_view.find_child("Destination1", true, false)
	if not _require(first != null and not first.pressed.has_connections(), "Completed visit is still clickable."):
		return
	var finished_place: Button = map_view.find_child("Place_loc_ferry", true, false)
	if not _require(finished_place.disabled and finished_place.find_child("MapNotice", true, false) == null,
		"Visited landmark still advertises dialogue."):
		return
	player.save_to_slot("map-authored", null, true)
	second = map_view.find_child("Destination2", true, false)
	second.pressed.emit()
	player._finish_typing()
	player.step_forward()
	if not _require(player.curr_scene_id == map_id, "Second visit did not return to the map."):
		return
	map_view = panel.find_child("ExplorationMap", true, false)
	if not _require(map_view != null, "Map closed before the player chose to leave."):
		return
	if not child_area.is_empty():
		map_view.find_child("MapBack", true, false).pressed.emit()
		map_view.find_child("MapBack", true, false).pressed.emit()
		var finished_region: Button = map_view.find_child("Area_" + areas[1], true, false)
		if not _require(finished_region.disabled and finished_region.find_child("MapNotice", true, false) == null,
			"Cleared subtrees still advertise dialogue."):
			return
	map_view.find_child("ContinueStory", true, false).pressed.emit()
	if not _require(player.curr_scene_id == next_id, "Leaving did not reach the next original scene."):
		return
	if not _require(player.load_from_slot("map-authored"), "Could not restore an in-progress exploration."):
		return
	map_view = panel.find_child("ExplorationMap", true, false)
	if not child_area.is_empty():
		var restored_portal: Button = map_view.find_child("Area_" + child_area, true, false)
		if restored_portal != null:
			restored_portal.pressed.emit()
	first = map_view.find_child("Destination1", true, false)
	second = map_view.find_child("Destination2", true, false)
	if not _require(not first.pressed.has_connections() and second.pressed.has_connections(), "Save did not restore visit completion."):
		return
	var spec: Dictionary = player.pkg["manifest"]["extensions"]["exploration_map"]
	if child_area.is_empty():
		spec["location_ids"] = ["loc_elsewhere"]
	else:
		spec["areas"][child_area].erase("background_asset")
	if not _require(player.load_from_slot("map-authored"), "The exploration save did not reload for another region."):
		return
	map_view = panel.find_child("ExplorationMap", true, false)
	if not _require(
		map_view.find_child("MapArt", true, false) == null
		and map_view.find_child("Destination2", true, false).pressed.has_connections(),
		"Art from another region should be hidden while its visit list remains available."
	):
		return
	print("EXPLORATION_MAP_OK")
	UITheme.shutdown()
	quit()
