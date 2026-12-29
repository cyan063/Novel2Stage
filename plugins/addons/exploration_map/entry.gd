extends Node

const MapCanvas = preload("res://scripts/ui/ui_exploration_map.gd")
const Lighting = preload("res://scripts/stage/scene_lighting.gd")

var _api: RefCounted
var _open_areas: Dictionary = {}
var _filter := 0


class VisitOptions extends UIModal:
	var source: Control

	func _init() -> void:
		super._init("", "", "map-pin", Vector2(500, 570), true)
		name = "VisitOptions"
		_title_lbl.max_lines_visible = 1
		_close_btn.text = "收起"
		_close_btn.variant = "secondary"

	func toggle(group: Control, target: Control = null) -> void:
		var same := source == group
		close()
		if same:
			return
		source = group
		var trigger: Button = group.get_node("MapCluster")
		set_title(trigger.get_meta("title"), "点击弹窗外、右键或按 Esc 收起")
		restore_focus_on_close(trigger)
		if target != null:
			_body_scroll.sort_children.connect(MapCanvas.keep_focus_visible.bind(_body_scroll),
				CONNECT_ONE_SHOT | CONNECT_DEFERRED)
		# Keep the pin's footprint unchanged while its rows are visible.
		for row in group.get_meta("rows"):
			row.reparent(body, false)
			row.show()
			if target == null and not row.disabled:
				target = row
		_body_scroll.scroll_vertical = 0
		show()
		_fit_card()
		if target == null:
			target = _close_btn
		target.grab_focus()

	func close() -> void:
		if not visible:
			return
		for row in body.get_children():
			row.hide()
			row.reparent(source, false)
		source = null
		_finish_close()

	func _input(event: InputEvent) -> void:
		if is_visible_in_tree() and event is InputEventMouseButton and event.pressed \
				and event.button_index == MOUSE_BUTTON_RIGHT:
			get_viewport().set_input_as_handled()
			close()

	func _unhandled_key_input(event: InputEvent) -> void:
		if is_visible_in_tree():
			super._unhandled_key_input(event)


func register(api: RefCounted) -> void:
	_api = api


func on_package_started(_pkg: Dictionary) -> void:
	_open_areas.clear()
	_filter = 0


func build_choice_view(
	presentation: String, config: Dictionary, options: Array, choose: Callable
) -> Control:
	if presentation != "exploration_map":
		return null

	var continue_id: String = str(config.get("continue_option_id", ""))
	if continue_id == "":
		return null
	var continue_index: int = -1
	var destinations: Array[int] = []
	for index in range(options.size()):
		var option: Dictionary = options[index]
		if not bool(option.get("allowed", false)) and not option.get("completed", false):
			continue
		if option.get("id") == continue_id:
			continue_index = index
		else:
			destinations.append(index)
	if continue_index < 0 or (destinations.is_empty() and not config.get("free_roam", false)):
		return null

	var root := Panel.new()
	root.name = "ExplorationMap"
	root.add_theme_stylebox_override("panel", UITheme.style("map.backdrop"))
	var center := CenterContainer.new()
	root.add_child(center)
	center.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	var content := VBoxContainer.new()
	content.add_theme_constant_override("separation", UITheme.space(3))
	center.add_child(content)
	var workspace := VBoxContainer.new()
	content.add_child(workspace)
	var pkg: Dictionary = _api.get_package()
	var manifest: Dictionary = pkg.get("manifest", {})
	var artwork: Variant = manifest.get("extensions", {}).get("exploration_map", {})
	var spec: Dictionary = artwork if artwork is Dictionary else {}
	var areas: Dictionary = spec.get("areas", {})
	var root_area: String = str(spec.get("root_area", ""))
	var scene_id: String = _api.get_current_scene_id()
	var scenes: Dictionary = pkg.get("scenes", {})
	var routes := _exploration_routes(spec, options, destinations, scenes)
	var current: Dictionary = scenes.get(scene_id, {})
	var initial_area: String = routes["owners"].get(current.get("location_id"), root_area)
	var current_area: String = str(_open_areas.get(scene_id, initial_area))
	if not areas.has(current_area):
		current_area = root_area
	var menu := VisitOptions.new()
	root.add_child(menu)
	menu.visibility_changed.connect(func() -> void:
		center.focus_behavior_recursive = (
			Control.FOCUS_BEHAVIOR_DISABLED if menu.visible else Control.FOCUS_BEHAVIOR_INHERITED
		)
	)
	var view := {"spec": spec, "options": options, "destinations": destinations, "routes": routes, "menu": menu}
	var navigate := _show_area.bind(root, workspace, view, choose, scene_id)
	navigate.call(current_area)
	root.resized.connect(_fit_art.bind(root, workspace))
	var proceed := MapCanvas.make_playback_marker(str(options[continue_index]["label"]), "exit", func() -> void:
		_open_areas.erase(scene_id)
		choose.call(continue_index)
	)
	proceed.name = "ContinueStory"
	proceed.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
	content.add_child(proceed)
	root.visibility_changed.connect(func() -> void:
		if root.is_visible_in_tree() and proceed.is_inside_tree() and not menu.visible:
			proceed.grab_focus()
	)
	return root


func _show_area(area_id: String, root: Control, workspace: VBoxContainer, view: Dictionary,
		choose: Callable, scene_id: String) -> void:
	view["menu"].close()
	for child in workspace.get_children():
		workspace.remove_child(child)
		child.queue_free()
	var areas: Dictionary = view["spec"].get("areas", {})
	var area: Dictionary = areas.get(area_id, {})
	var navigate := _show_area.bind(root, workspace, view, choose, scene_id)
	var header := HFlowContainer.new()
	header.add_theme_constant_override("h_separation", UITheme.space(2))
	workspace.add_child(header)
	if not area.is_empty():
		_open_areas[scene_id] = area_id
		var parent: Variant = area.get("parent_id")
		if parent is String and areas.has(parent):
			var back := MapCanvas.make_playback_marker("← 返回上级", "nav",
				navigate.bind(parent), view["routes"]["areas"].has(parent))
			back.name = "MapBack"
			header.add_child(back)
		var title := UITheme.label(str(area.get("name", "")), "text_primary", "font_size_base", true)
		title.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
		title.clip_text = true
		title.custom_minimum_size.x = UITheme.px(110)
		title.tooltip_text = title.text
		header.add_child(title)
	var mode := OptionButton.new()
	mode.name = "MapFilter"
	for label in ["默认显示", "仅看可互动", "显示全部"]:
		mode.add_item(label)
	mode.select(_filter)
	UIInputStyle.apply(mode)
	mode.item_selected.connect(func(index: int) -> void:
		_filter = index
		navigate.call(area_id)
		workspace.find_child("MapFilter", true, false).grab_focus()
	)
	header.add_child(mode)
	if not view["routes"]["places"].is_empty():
		_visit_directory(view, header, workspace, navigate)
	else:
		header.add_child(UITheme.label("暂无可拜访事件", "text_muted", "font_size_hud"))
	workspace.add_child(_build_map(view, area_id, choose, navigate))
	_fit_art(root, workspace)


func _visit_directory(view: Dictionary, header: Control, workspace: Control, navigate: Callable) -> void:
	var search := LineEdit.new()
	search.name = "VisitSearch"
	search.placeholder_text = "人物、地点或事件"
	search.clear_button_enabled = true
	search.custom_minimum_size.x = UITheme.px(172)
	UIInputStyle.apply(search)
	header.add_child(search)
	var picker := OptionButton.new()
	picker.name = "VisitDirectory"
	picker.fit_to_longest_item = false
	picker.custom_minimum_size.x = UITheme.px(148)
	picker.tooltip_text = "在地图上定位当前可拜访的事件"
	picker.add_theme_stylebox_override("normal", UITheme.style("map.nav"))
	picker.add_theme_font_size_override("font_size", UITheme.fsize("font_size_hud"))
	picker.add_theme_color_override("font_color", UITheme.text_color("map.nav"))
	header.add_child(picker)
	var pkg: Dictionary = _api.get_package()
	var spec: Dictionary = view["spec"]
	var places: Dictionary = view["routes"]["places"]
	var entries: Array = []
	for location in places:
		var owner: String = view["routes"]["owners"].get(location, spec.get("root_area", ""))
		var region: String = spec.get("areas", {}).get(owner, {}).get("name", "")
		var place := _location_name(pkg.get("locations_by_id", {}), location)
		for index in places[location]:
			var option: Dictionary = view["options"][index]
			var target: Dictionary = pkg["scenes"].get(option.get("to", ""), {})
			var parts := PackedStringArray()
			for person in _people_at(target, option.get("extensions")):
				parts.append(person["name"])
			if region != "":
				parts.append(region)
			if place != "" and place != region:
				parts.append(place)
			parts.append(option["label"])
			entries.append([" · ".join(parts), owner, index])
	var filter_entries := func(query: String) -> void:
		picker.clear()
		picker.add_item("拜访一览")
		for entry in entries:
			if query.strip_edges().is_empty() or entry[0].findn(query.strip_edges()) >= 0:
				picker.add_item(entry[0])
				picker.set_item_metadata(picker.item_count - 1, entry)
		picker.set_item_text(0, "拜访一览（%d）" % (picker.item_count - 1))
		picker.set_item_disabled(0, true)
		picker.disabled = picker.item_count == 1
	search.text_changed.connect(filter_entries)
	filter_entries.call("")
	picker.item_selected.connect(func(item: int) -> void:
		var entry: Array = picker.get_item_metadata(item)
		navigate.call(entry[1])
		var button: Control = workspace.find_child("Destination%d" % entry[2], true, false)
		if button != null:
			if not button.visible:
				view["menu"].toggle(button.get_parent(), button)
			else:
				button.grab_focus()
	)
	search.text_submitted.connect(func(_text: String) -> void:
		if picker.item_count == 2:
			picker.item_selected.emit(1)
		elif not picker.disabled:
			picker.show_popup()
	)


func _fit_art(root: Control, workspace: VBoxContainer) -> void:
	var map: Control = workspace.get_node_or_null("MapDestinations")
	if map == null:
		return
	var canvas: Control = map.get_node_or_null("MapArt")
	if canvas != null and root.size.x > 0.0:
		var list := map.get_node_or_null("UnmappedDestinations") as Control
		var reserve := UITheme.px(184) + (list.custom_minimum_size.y if list != null else 0.0)
		canvas.fit(Vector2(root.size.x * 0.97, maxf(64, root.size.y - reserve)))


func _build_map(view: Dictionary, area_id: String, choose: Callable, navigate: Callable) -> VBoxContainer:
	var options: Array = view["options"]
	var destinations: Array = view["destinations"]
	var full_spec: Dictionary = view["spec"]
	var routes: Dictionary = view["routes"]
	var map := VBoxContainer.new()
	map.name = "MapDestinations"
	map.add_theme_constant_override("separation", UITheme.space(3))
	var pkg: Dictionary = _api.get_package()
	var scenes: Dictionary = pkg.get("scenes", {})
	var locations: Dictionary = pkg.get("locations_by_id", {})
	var current: Dictionary = scenes.get(_api.get_current_scene_id(), {})
	var atmosphere: Dictionary = _api.get_scene_atmosphere()
	var current_location: String = str(current.get("location_id", ""))
	var current_name: String = _location_name(locations, current_location)
	var details := PackedStringArray()
	if not current_name.is_empty():
		details.append("当前位置 · " + current_name)
	var period_label := Lighting.label(str(atmosphere.get("time_of_day", "unknown")))
	if not period_label.is_empty():
		details.append(period_label)
	if not details.is_empty():
		map.add_child(UITheme.label(" · ".join(details), "text_muted", "font_size_hud"))

	var areas: Dictionary = full_spec.get("areas", {})
	var hierarchical: bool = areas.has(area_id)
	var spec: Dictionary = areas[area_id] if hierarchical else full_spec
	var anchors: Variant = spec.get("locations", {})
	var covered: Variant = spec.get("location_ids")
	var show_art: bool = hierarchical or not covered is Array or current_location in covered or destinations.any(
		func(index: int) -> bool:
			var option: Dictionary = options[index]
			return _destination_location(scenes.get(option.get("to", ""), {}), option.get("extensions")) in covered
	)
	var background: Texture2D
	var base_asset := str(spec.get("background_asset", ""))
	var art_asset := base_asset
	if show_art:
		art_asset = Lighting.variant_asset(pkg.get("assets_by_id", {}), base_asset,
			str(atmosphere.get("time_of_day", "unknown")), spec.get("time_variants"))
		background = _api.load_asset_texture(art_asset)
		if background == null and art_asset != base_asset:
			art_asset = base_asset
			background = _api.load_asset_texture(art_asset)
	var canvas: Control
	if background != null:
		canvas = MapCanvas.new(background, Vector2(640, 320), true)
		canvas.art_tint = Lighting.tint(atmosphere, pkg, art_asset, art_asset != base_asset)
		canvas.name = "MapArt"
		map.add_child(canvas)
	var scroll := ScrollContainer.new()
	scroll.name = "UnmappedDestinations"
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_SHOW_ALWAYS
	scroll.follow_focus = true
	var points := VBoxContainer.new()
	points.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	points.add_theme_constant_override("separation", UITheme.space(2))
	scroll.add_child(points)
	var markers: Dictionary = {}
	var markers_by_point: Dictionary = {}
	var portals: Dictionary = spec.get("portals", {})
	var dense: bool = anchors is Dictionary and anchors.size() + portals.size() > 12
	var compact := _filter == 1 or (_filter == 0 and dense)
	var groups: Dictionary = {}
	for members in spec.get("groups", []):
		if members is Array and not members.is_empty():
			for key in members:
				groups[key] = members[0]
	var lists := {}
	if hierarchical:
		for child_id in areas:
			var child: Dictionary = areas[child_id]
			if child.get("parent_id") != area_id:
				continue
			var group := _pin_group(markers_by_point, portals.get(child_id), dense) if canvas != null else null
			var pending: bool = routes["areas"].has(child_id)
			if not pending and compact:
				continue
			var action := navigate.bind(child_id) if pending else Callable()
			var button := MapCanvas.make_playback_marker(str(child["name"]), "region" if pending else "place",
				action, pending, [], "map", routes["areas"].get(child_id, 0))
			button.set_meta("visits", routes["areas"].get(child_id, 0))
			button.tooltip_text = str(child["name"]) + (" · 有可交谈人物" if pending else " · 当前没有可交谈人物")
			button.name = "Area_" + str(child_id)
			if group != null:
				if pending:
					group.set_meta("map_pending", true)
				button.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
				group.add_child(button)
			else:
				points.add_child(button)
	if canvas != null and anchors is Dictionary:
		for location_id in anchors:
			var place: String = _location_name(locations, str(location_id))
			var marker := _pin_group(markers_by_point, anchors[location_id], dense)
			if place == "" or marker == null:
				continue
			var ready: Array = routes["places"].get(location_id, [])
			if ready.is_empty() and compact and (_filter == 1 or location_id != current_location):
				continue
			var action := Callable()
			if ready.size() == 1:
				action = choose.bind(ready[0])
			elif ready.size() > 1:
				action = view["menu"].toggle.bind(marker)
			if not ready.is_empty():
				marker.set_meta("map_pending", true)
			var label := MapCanvas.make_playback_marker(place, "place" if ready.is_empty() else "landmark", action, not ready.is_empty(), [], "", ready.size())
			label.set_meta("place", place)
			label.name = "Place_" + str(location_id)
			label.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
			marker.add_child(label)
			markers[location_id] = marker

	for index in destinations:
		var option: Dictionary = options[index]
		var target: Dictionary = scenes.get(option.get("to", ""), {})
		var meta: Variant = option.get("extensions")
		var location_id: String = _destination_location(target, meta)
		if hierarchical and routes["owners"].get(location_id, full_spec["root_area"]) != area_id:
			continue
		var place: String = _location_name(locations, location_id)
		var completed: bool = option.get("completed", false)
		if completed and _filter == 1:
			continue
		var caption: String = str(option["label"])
		var show_place := not markers.has(location_id) or dense or groups.has(location_id)
		if place != "" and show_place:
			caption = place + " · " + caption
		var action: Callable = Callable() if completed else choose.bind(index)
		var destination := MapCanvas.make_playback_marker(caption, "done" if completed else "visit",
			action, not completed and not markers.has(location_id), _people_at(target, meta))
		destination.name = "Destination%d" % index
		destination.set_meta("visits", 0 if completed else 1)
		destination.visible = not completed or _filter == 2
		if not show_place and place != "":
			destination.tooltip_text = place + " · " + destination.tooltip_text
		destination.accessibility_name = destination.tooltip_text
		if markers.has(location_id):
			markers[location_id].add_child(destination)
		elif destination.visible:
			var key: String = groups.get(location_id, location_id)
			if not lists.has(key):
				lists[key] = VBoxContainer.new()
				points.add_child(lists[key])
			lists[key].add_child(destination)
		else:
			destination.free()
	for marker in markers_by_point.values():
		if marker.get_child_count() == 0:
			marker.free()
			continue
		_collapse_group(marker, "", view["menu"])
		canvas.add_pin(marker.get_meta("anchor"), marker)
	for key in lists:
		_collapse_group(lists[key], _location_name(locations, key), view["menu"])
	if points.get_child_count() > 0:
		var max_height: int = 145 if canvas != null else 340
		scroll.custom_minimum_size.y = UITheme.px(clampi(points.get_child_count() * 76, 76, max_height))
		map.add_child(scroll)
	else:
		scroll.free()

	if canvas != null:
		return map
	var visited := PackedStringArray()
	for scene_id in _api.get_visited_scene_ids():
		var scene: Dictionary = scenes.get(scene_id, {})
		if scene.get("timeline", "present") != "present":
			continue
		var place_name: String = _location_name(locations, str(scene.get("location_id", "")))
		if place_name != "" and place_name != current_name and not visited.has(place_name):
			visited.append(place_name)
	if not visited.is_empty():
		var known := UITheme.label("到访过 · " + "、".join(visited), "text_muted", "font_size_hud")
		known.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		known.max_lines_visible = 2
		known.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
		map.add_child(known)
	return map


func _pin_group(groups: Dictionary, coords: Variant, dense: bool) -> VBoxContainer:
	if not _valid_point(coords):
		return null
	var point := Vector2(float(coords[0]), float(coords[1]))
	var key := (point * Vector2(4, 3)).floor().min(Vector2(3, 2)) if dense else point
	if groups.has(key):
		return groups[key]
	var group := VBoxContainer.new()
	# Anchor each cell before filtering out completed visits.
	group.set_meta("anchor", point)
	group.mouse_filter = Control.MOUSE_FILTER_IGNORE
	group.add_theme_constant_override("separation", UITheme.px(3))
	groups[key] = group
	return group


func _valid_point(coords: Variant) -> bool:
	if not coords is Array or coords.size() != 2:
		return false
	if typeof(coords[0]) not in [TYPE_FLOAT, TYPE_INT] or typeof(coords[1]) not in [TYPE_FLOAT, TYPE_INT]:
		return false
	var point := Vector2(float(coords[0]), float(coords[1]))
	return point.is_finite() and point == point.clamp(Vector2.ZERO, Vector2.ONE)


func _collapse_group(group: Control, title: String, menu: VisitOptions) -> void:
	var count := 0
	var places := PackedStringArray()
	var rows: Array[Control] = []
	for child: Control in group.get_children():
		if child.has_meta("place"):
			places.append(child.get_meta("place"))
			if _filter == 2 and child.disabled:
				rows.append(child)
		elif child.visible:
			rows.append(child)
			count += int(child.get_meta("visits", 0))
	if rows.size() < 2 and places.size() < 2:
		return
	if not places.is_empty():
		title = places[0]
		if places.size() > 1:
			title = "%s等%d处" % [title.left(5), places.size()]
	if title.is_empty():
		title = "附近地点"
	for child: Control in group.get_children():
		child.hide()
	var action := menu.toggle.bind(group) if not rows.is_empty() else Callable()
	var button := MapCanvas.make_playback_marker(title, "landmark" if count else "place",
		action, count > 0, [], "", count)
	button.name = "MapCluster"
	button.set_meta("title", title)
	button.tooltip_text = "%s · 可拜访 %d" % ["、".join(places) if not places.is_empty() else title, count]
	button.accessibility_name = button.tooltip_text
	group.add_child(button)
	group.move_child(button, 0)
	group.set_meta("rows", rows)


func _exploration_routes(spec: Dictionary, options: Array, destinations: Array,
		scenes: Dictionary) -> Dictionary:
	var areas: Dictionary = spec.get("areas", {})
	var owners: Dictionary = {}
	for area_id in areas:
		for location in areas[area_id].get("location_ids", []):
			owners[location] = area_id
	var places: Dictionary = {}
	var pending_areas: Dictionary = {}
	for index in destinations:
		var option: Dictionary = options[index]
		if option.get("completed", false) or not option.get("allowed", false):
			continue
		var location := _destination_location(scenes.get(option.get("to", ""), {}), option.get("extensions"))
		if not places.has(location):
			places[location] = []
		places[location].append(index)
		var node: Variant = owners.get(location, spec.get("root_area"))
		var seen := {}
		while areas.has(node) and not seen.has(node):
			seen[node] = true
			pending_areas[node] = int(pending_areas.get(node, 0)) + 1
			node = areas[node].get("parent_id")
	return {"owners": owners, "places": places, "areas": pending_areas}


func _destination_location(target: Dictionary, meta: Variant) -> String:
	var location: Variant = target.get("location_id")
	if not location is String or location == "":
		location = meta.get("location_id") if meta is Dictionary else null
	return location if location is String else ""


func _people_at(target: Dictionary, meta: Variant) -> Array:
	var ids: Array = []
	if meta is Dictionary:
		if meta.get("character_ids") is Array:
			ids = meta["character_ids"].duplicate()
		elif meta.get("character_id") is String:
			ids.append(meta["character_id"])
	var variants: Dictionary = target.get("character_variants", {})
	if ids.is_empty():
		for block in target.get("blocks", []):
			if block.get("condition") != null and block.get("condition") != "":
				continue
			if block.get("type") == "dialogue":
				ids.append(block.get("speaker", ""))
			elif block.get("command") == "show" and not bool(block.get("backstage", false)):
				ids.append(block.get("character", ""))
			elif block.get("type") == "narration":
				ids.append(block.get("actor", ""))
		ids.append_array(variants.keys())
	var people: Array = []
	var seen: Dictionary = {}
	for id in ids:
		if not id is String or seen.has(id):
			continue
		seen[id] = true
		var person: Dictionary = _api.get_character_marker(id, str(variants.get(id, "default")))
		if not person.is_empty():
			people.append(person)
		if people.size() == 2:
			break
	return people


func _location_name(locations: Dictionary, location_id: String) -> String:
	var location: Dictionary = locations.get(location_id, {})
	return str(location.get("display_name", ""))
