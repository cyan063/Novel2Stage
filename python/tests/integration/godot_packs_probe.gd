extends SceneTree

const Studio = preload("res://scripts/studio/studio_view.gd")

class Catalog extends Node:
	var is_ready := true

	func request_json(_method: String, path: String, _body = null, _timeout := 0.0) -> Dictionary:
		if path.begins_with("/api/studio/libraries"):
			var rows := []
			for i in 20:
				rows.append({"id": str(i), "name": "素材 %d" % i, "kind": "cg"})
			return {"_status": 200, "libraries": rows}
		var data: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(OS.get_cmdline_user_args()[0]))
		data["_status"] = 200
		data["tools"] = [{"id": "exploration_map", "tool_kind": "addon", "valid": true}]
		return data

class Host extends PluginHost:
	func set_addon_enabled(addon_id: String, enabled: bool) -> void:
		assert(enabled and addon_id == "exploration_map")
		disabled_addons.erase(addon_id)


func _initialize() -> void:
	_run.call_deferred()


func _run() -> void:
	var home := preload("res://scripts/home/home_view.gd").new()
	root.add_child(home)
	home.set_projects([{"project_id": "first"}, {"project_id": "second", "genre_preset": "old"}])
	home.set_recent("second")
	var actions := []
	home.action_requested.connect(func(action, payload): actions.append([action, payload]))
	home.project_meta_saved.connect(func(pid, changes): actions.append([pid, changes]))
	assert(home.prop_plan_btn == null)
	home.prop_reading.select(2)
	home.prop_save_btn.pressed.emit()
	assert(actions[0][1].adaptation_mode == "stage_brief")
	assert(actions.size() == 1 and actions[0][0] == "second" and not actions[0][1].has("genre_preset"))
	home.queue_free()
	var studio := Studio.new()
	root.add_child(studio)
	assert(not studio.pages.has_page("plan") and studio.plan_page == null)
	assert(studio.import_dialog.preset_opt == null)
	var payload: Dictionary = studio.import_dialog.build_payload()
	assert(not payload.has("genre_preset"))
	assert(payload.quality_tier == "balanced" and payload.adaptation_mode == "stage_condensed")
	studio.import_dialog.adaptation_opt.select(2)
	assert(studio.import_dialog.build_payload().adaptation_mode == "stage_brief")
	studio.daemon = Catalog.new()
	studio.add_child(studio.daemon)
	studio.plugin_host = Host.new()
	studio.add_child(studio.plugin_host)
	studio.plugin_host.scan_local_plugins(OS.get_cmdline_user_args()[0].get_base_dir().path_join("empty"))
	var packs: Array = studio.plugin_host.fx_packs_list
	assert(packs.size() == 2 and packs[0].id == "n2s_stage_fx" and packs[1].id == "cloud_moods")
	studio.plugin_host.loaded_addons.append("exploration_map")
	studio.plugin_host.disabled_addons["exploration_map"] = true
	var assets = studio.assets_page
	var opened := []
	studio.library_requested.connect(func(): opened.append("library"))
	studio.fx_packs_requested.connect(func(): opened.append("fx"))
	assets.set_coverage({"pack_ready": false})
	var library_button = assets.body_box.get_child(0).get_child(-1)
	assert(library_button.text == "素材库")
	library_button.pressed.emit()
	assets.select_subpage("fx")
	var tabs: Array = assets.nav_row.get_children()
	assets.set_portraits({"project_id":"fx", "characters":[]})
	assert(tabs == assets.nav_row.get_children())
	assert(assets.body_box.get_child(0) is UIEmptyState)
	var fx_button = assets.body_box.get_child(0).get_child(-1)
	assert(fx_button.text == "选择特效扩展")
	fx_button.pressed.emit()
	assert(opened == ["library", "fx"])
	await studio.open_library_view()
	var materials = studio.library_view
	assert(materials._progress.indeterminate and materials._select_all.disabled)
	while materials.is_processing():
		await process_frame
	assert(materials._checks.size() == 20 and not materials._progress.visible)
	materials._select_all.pressed.emit()
	materials._sort.item_selected.emit(0)
	assert(materials.is_processing())
	materials._side.get_child(-1).pressed.emit()
	await process_frame
	assert(materials._kind == "stage_fx" and materials._grid.get_child_count() == 2)
	assert(not materials.is_processing() and materials._selected_ids().is_empty())
	materials._preselect_kind({"bgm": 2, "ambient": 1, "sfx": 2})
	assert(materials._kind_seg.current_id() == "sfx")
	materials._preselect_kind({"cg": 2})
	assert(materials._kind_seg.current_id() == "cg")
	await studio.open_packs_view("fx")
	var page = studio.packs_view
	await process_frame
	assert(page._rows("fx").size() == 1 and page._rows("fx")[0].id == "sample")
	assert(page.KIND_META.map(func(m): return m.id) == ["theme", "fx", "tools"])
	var kinds := {}
	for card in materials._grid.get_children() + page._grid.get_children():
		var button: UIButton = card.get_child(0).get_child(-1)
		assert(not button.disabled)
		button.pressed.emit()
		var preview: UIModal = (materials if materials.is_ancestor_of(card) else page).get_child(-1)
		await process_frame
		await process_frame
		if preview.get_script() == preload("res://scripts/workshop/fx_library.gd"):
			var library: Variant = preview
			assert(library._list.item_count == 120)
			var soft: UIToggle = library._soft
			var initial: Dictionary = library._value()
			soft.button_pressed = not soft.button_pressed
			assert(soft.accessibility_name == "柔和预览" and library._value() == initial)
			soft.button_pressed = not soft.button_pressed
			for i in library._list.item_count:
				library._select(i)
				await process_frame
				var value: Dictionary = library._value()
				var stage: StageCanvas = library._stage
				if value.effect not in ["camera_push", "screen_shake", "flash"]:
					assert(stage._flipbook_layer.get_child_count() + stage._ground_fx_layer.get_child_count() == 1)
			library._search.text = "天雷"
			library._filter()
			assert(library._value().effect == "tribulation")
			assert("天雷劈下" in library._info.text)
			library._controls.x.value = 34
			assert(is_equal_approx(library._value().params.x, .34))
			var canvas: StageCanvas = library._stage
			canvas.apply_scene_atmosphere({"weather":"rain"})
			canvas.apply_visual_effect("meteor", "start", {"intensity":.55})
			var snap := canvas.capture_snapshot()
			canvas.apply_scene_atmosphere({"weather":"clear"})
			assert(not canvas.capture_snapshot().persistent_effects.has("rain"))
			canvas.restore_snapshot(snap)
			assert(canvas.capture_snapshot().persistent_effects == snap.persistent_effects)
			kinds["library"] = true
		elif preview._choices == null:
			assert(preview._bubbles.size() > 1 and preview._bubbles[0].size.x > 0)
			kinds["bubble"] = true
		else:
			for i in preview._choices.item_count:
				preview._choices.item_selected.emit(i)
				await process_frame
				await process_frame
				var item: Array = preview._choices.get_item_metadata(i)
				kinds[item[0]] = true
				var stage: StageCanvas = preview._stage
				match item[0]:
					"particles":
						assert(stage.weather_particles.emitting)
						assert(stage.weather_particles.amount == maxi(12, int(item[2].get("amount", 40))))
					"flipbooks":
						assert(stage._flipbook_layer.get_child_count() + stage._ground_fx_layer.get_child_count() > 0)
					"masks":
						assert(stage.bg_front.material is ShaderMaterial)
						stage.set_background("dark", 0.6, "ink_wipe")
						assert(stage._flipbook_layer.get_child(-1).effect == "ink_bloom")
		preview._finish_close()
		await process_frame
	assert(kinds.size() == 5)
	var panel := StoryboardPanel.new()
	root.add_child(panel)
	var edits: Array[Dictionary] = []
	panel.override_submitted.connect(func(edit: Dictionary) -> void: edits.append(edit))
	panel.set_scene_detail({"segments":[{"segment_id":"p1.s1","text":"风起。","effects":[{"effect":"sakura"}]}]})
	panel._fx_tags.get_child(0).pressed.emit()
	assert(edits[0].op == "remove_effect" and edits[0].anchor.effect == "sakura")
	panel._fx_add.pressed.emit()
	var picker = root.get_child(-1)
	picker._search.text = "法阵"
	picker._filter()
	picker._controls.duration.value = 1.75
	picker._insert.pressed.emit()
	assert(edits[1].op == "add_effect" and edits[1].anchor.segment == "p1.s1")
	assert(edits[1].value.effect == "magic_circle" and edits[1].value.params.duration == 1.75)
	panel.queue_free()
	page.select_kind("tools")
	await process_frame
	var toggle: UIToggle = page._grid.get_child(0).get_child(0).get_child(0).get_child(-1)
	assert(not toggle.disabled and not toggle.button_pressed)
	toggle.button_pressed = true
	await studio.refresh_packs()
	assert(page._rows("tools")[0]["in_plan"])
	studio._set_current_project({"project_id": "second"})
	await studio.open_packs_view("fx", true)
	assert(page._has_project and not page._side_panel.visible and page._kind == "fx")
	await studio.open_packs_view()
	assert(not page._has_project and page._side_panel.visible and page._kind == "theme")
	await studio.open_library_view(true)
	assert(materials._has_project)
	await studio.open_library_view()
	assert(not materials._has_project)
	print("PACK_PREVIEWS_OK")
	UITheme.shutdown()
	quit()
