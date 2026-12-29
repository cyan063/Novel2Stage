extends SceneTree

const Studio = preload("res://scripts/studio/studio_view.gd")
const Picker = preload("res://scripts/workshop/library_picker.gd")


func _initialize() -> void:
	_run.call_deferred()


func _run() -> void:
	var studio := Studio.new()
	root.add_child(studio)
	var args := OS.get_cmdline_user_args()
	studio.boot_studio(null, args[0], args[1])
	assert(not studio.daemon.is_ready)
	studio.open_library_view()
	var page = studio.library_view
	assert(page._load_view.is_visible_in_tree() and page._load_view._progress.indeterminate)
	assert(not page._main.visible)
	while page._refresh.disabled or page.is_processing() or not studio.project_catalog_loaded:
		await process_frame
	studio._set_current_project({})
	assert(studio.current_project_id().is_empty() and not page._has_project)
	assert(not page._load_view.visible and not page._load_error.visible)
	var cards: Array = page._grid.get_children()
	studio.close_library_view()
	studio.open_library_view()
	assert(page._main.visible and page._progress.indeterminate)
	assert(page._grid.get_children() == cards and page._actions[0].disabled)
	while page._refresh.disabled:
		await process_frame
	assert(page._grid.get_children() == cards and not page._actions[0].disabled)
	assert(not page._progress.indeterminate)
	var seen := {}
	for button in page._grid.find_children("*", "Button", true, false):
		if button.text != "预览素材":
			continue
		button.pressed.emit()
		var picker: Picker = page.get_child(-1)
		assert(picker.browsing and picker._apply == null)
		assert(picker._load_view.is_visible_in_tree())
		await _loaded(picker)
		var kind: String = picker._selected.asset_kind
		seen[kind] = true
		assert(picker._detail.visible and picker._tags.get_child_count() > 0)
		if kind == "cg":
			assert(picker._texture.texture != null)
			if picker.scope.library == "art":
				assert(picker._list.item_count == 1)
				picker._finish_close()
				continue
			assert(picker._list.item_count == 2)
			var first := picker._texture.texture
			picker._list.item_selected.emit(1)
			assert(picker._progress.indeterminate)
			await _loaded(picker)
			assert(picker._selected.asset_kind == "voice" and not picker.choosing_line())
			assert(picker._controls.visible and picker._texture.texture == null)
			picker._play.pressed.emit()
			picker._list.item_selected.emit(0)
			assert(not picker._player.playing)
			assert(picker._texture.texture == first and not picker._progress.visible)
			await _loaded(picker)
			assert(not picker._controls.visible and picker._texture.texture != null)
		elif kind == "portrait":
			assert(picker._texture.texture != null and picker._zoom.visible)
			picker._zoom.pressed.emit()
			var viewer = picker.get_child(-1)
			assert(viewer.is_open() and viewer._picture.texture == picker._texture.texture)
			viewer._finish_close()
			picker._query.text = "古风 长衫"
			picker._query.text_submitted.emit(picker._query.text)
			await _loaded(picker)
			assert(picker._tags.get_children().any(func(tag): return tag.text == "长衫"))
			assert("定妆照" not in picker._status.text)
		elif kind == "background":
			assert(picker._texture.texture != null and not picker._controls.visible)
		else:
			assert(picker._player.stream != null and not picker._player.playing)
			picker._play.pressed.emit()
			assert(picker._player.playing)
			if kind == "sfx":
				var stream := picker._player.stream
				assert(not picker._next.disabled)
				picker._next.pressed.emit()
				assert(not picker._player.playing)
				await _loaded(picker)
				assert(picker._offset == 50 and not picker._previous.disabled)
				picker._previous.pressed.emit()
				assert(picker._offset == 0 and picker._list.item_count == 50)
				assert(picker._player.stream == stream and not picker._load_view.visible)
			else:
				picker._play.pressed.emit()
				picker._seek.value = 2.0
				picker._play.pressed.emit()
				assert(picker._player.playing and picker._seek.value == 2.0)
		picker._finish_close()
		assert(not picker._player.playing)
		await process_frame
	assert(seen.has_all(["portrait", "sfx", "bgm", "cg"]))
	studio.daemon.is_ready = false
	await studio.refresh_libraries()
	assert(page._load_error.visible and not page._progress.indeterminate)
	assert(page._grid.get_children() == cards and page._actions[0].disabled)
	studio.daemon.is_ready = true
	await studio.refresh_libraries()
	assert(not page._load_error.visible and not page._actions[0].disabled)
	assert(studio._library_pages.is_empty() and studio._library_previews.is_empty())
	await _check_library_controls(studio)
	print("LIBRARY_PREVIEW_OK")
	UITheme.shutdown()
	quit()


func _check_library_controls(studio: Studio) -> void:
	var page = studio.library_view
	assert(page._checks.size() == 2)
	page._sort.select(4)
	page._sort.item_selected.emit(4)
	assert(page._shown[0].kind == "portrait" and page._shown[-1].kind == "stage_fx")
	page._change_filter("cg")
	assert(page._shown[0].id == "art" and page._tag_counts["相见"] == 2)
	assert(page._tags.item_count == 2 and page._tag_groups.has("男"))
	assert("encounter" in page._tag_groups["相见"])
	for query in ["初雪", "ENCOUNTER", "Male"]:
		page._show_tags(query)
		assert(page._tags.item_count == 1 and not page._tags.is_item_disabled(0))
		assert(page._tags.get_item_metadata(0) == ("男" if query == "Male" else query.to_lower()))
	page._show_tags("")
	page._checks.art.button_pressed = true
	page._sort.select(2)
	page._sort.item_selected.emit(2)
	assert(page._shown[0].id == "mixed" and page._selected_ids() == ["art"])
	page._invert.pressed.emit()
	assert(page._selected_ids() == ["mixed"])
	page._select_all.pressed.emit()
	assert(page._selected_ids().size() == 2)
	page._tag_search.text = "相见"
	page._tag_search.text_changed.emit("相见")
	assert(page._tags.item_count == 1)
	page._tags.item_selected.emit(0)
	var picker: Picker = page.get_child(-1)
	await _loaded(picker)
	assert(picker.browsing and picker._total == 2 and picker._texture.texture != null)
	assert(picker._selected.browse_tags.count("男") == 1 and "male" not in picker._selected.browse_tags)
	picker._list.item_selected.emit(1)
	await _loaded(picker)
	assert(picker._selected.library == "art" and picker._texture.texture != null)
	picker._finish_close()
	page._source.select(1, true)
	assert(page._selected_ids().is_empty() and page._tag_counts["相见"] == 1)
	assert(page._tags.get_item_metadata(0) == "相见")
	page._show_tags("")
	assert(page._tags.is_item_disabled(0))
	page._select_all.pressed.emit()
	assert(page._selected_ids() == ["art"])
	page._disable.pressed.emit()
	while page._saving:
		await process_frame
	assert(not page._shown[0].enabled)
	page._source.select(2, true)
	assert(page._shown.size() == 1 and page._shown[0].enabled)
	await studio._on_library_enabled("art", true)
	studio._current_project = {"project_id": "story"}
	studio.open_library_view(true)
	assert(page._load_view.visible and not page._main.visible and page._back_btn.text == "返回工坊")
	while page._refresh.disabled:
		await process_frame
	assert(page.plan_libraries == ["mixed"])
	page._change_filter("cg")
	page._source.select(1, true)
	page._select_all.pressed.emit()
	page._enable.pressed.emit()
	while page._saving:
		await process_frame
	assert(page.plan_libraries == ["mixed", "art"])
	page._disable.pressed.emit()
	while page._saving:
		await process_frame
	assert(page.plan_libraries == ["mixed"])
	studio.open_library_view()
	assert(page._main.visible and not page._has_project and page.plan_libraries.is_empty())
	studio.close_library_view()
	await studio.open_library_view(true)
	assert(page._has_project and page.plan_libraries == ["mixed"])


func _loaded(picker: Picker) -> void:
	while picker._load_view.visible or picker._progress.visible:
		await process_frame
	assert(not picker._selected.is_empty(), picker._status.text)
