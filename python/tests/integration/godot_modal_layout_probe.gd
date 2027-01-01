extends SceneTree

const HomeView = preload("res://scripts/home/home_view.gd")
const BackgroundInspector = preload("res://scripts/workshop/background_inspector.gd")
const ExplorationMapInspector = preload("res://scripts/workshop/exploration_map_inspector.gd")
const AssetsPage = preload("res://scripts/workshop/assets_page.gd")
const ThemeRegistry = preload("res://scripts/core/theme_registry.gd")
const StudioView = preload("res://scripts/studio/studio_view.gd")

var _errors: Array[String] = []
var _delete_requests: Array[String] = []


func _initialize() -> void:
	_run.call_deferred()


func _settle() -> void:
	for _frame in range(8):
		await process_frame


func _check_button(modal: UIModal, button: Control) -> void:
	var interior: Control = modal.card.get_child(0)
	var rect: Rect2 = button.get_global_rect()
	if not button.is_visible_in_tree() or not interior.get_global_rect().grow(1).encloses(rect):
		_errors.append("%s: clipped button %s at %s" % [modal.title_text, button, rect])


func _click(button: Control) -> void:
	var click := InputEventMouseButton.new()
	click.button_index = MOUSE_BUTTON_LEFT
	click.position = button.get_global_rect().get_center()
	click.pressed = true
	root.push_input(click, true)
	click.pressed = false
	root.push_input(click, true)


func _background_rects(background: BackgroundInspector) -> Array[Rect2]:
	return [
		background.card.get_global_rect(),
		background._frame.get_global_rect(),
		background._description.get_global_rect(),
		background._generate.get_global_rect(),
		background.footer.get_global_rect(),
	]


func _check_background_form(window: Vector2i) -> void:
	root.size = window
	var background := BackgroundInspector.new("layout_probe", "loc_inn", "断桥客栈")
	root.add_child(background)
	background.open()
	await _settle()
	var opening_rects := _background_rects(background)
	var inventory := {
		"prompt": "客栈有一扇木门",
		"unit_price": 0.1,
		"preview_character": "actor",
		"preview_character_name": "旅人",
		"reference_kind": "portrait",
		"reference_name": "旧参考",
		"style_references": [{"kind": "background", "id": "loc_bridge", "label": "断桥"}],
	}
	background.show_inventory(inventory)
	await _settle()
	if opening_rects != _background_rects(background):
		_errors.append("The background modal moved when the inventory loaded at %s." % window)
	var texture := GradientTexture2D.new()
	var portrait := GradientTexture2D.new()
	background.show_preview(texture, portrait, background._revision)
	await _settle()
	if background._frame.texture != texture or background._dialogue.visible or background._stage.visible:
		_errors.append("Backgrounds must open on the original texture even with an available portrait.")
	background._mode.get_popup().index_pressed.emit(1)
	await _settle()
	if not background._dialogue.visible or not background._stage.stage_state.has("preview"):
		_errors.append("Selecting a stage preview must display the separate portrait and dialogue.")
	elif background._stage.slots_by_char.preview.get_node("BreathPivot/Sprite").texture != portrait:
		_errors.append("The stage preview must use the supplied portrait.")
	background._mode.get_popup().index_pressed.emit(0)
	await _settle()
	if background._frame.texture != texture or not background._stage.stage_state.is_empty() or background._dialogue.visible:
		_errors.append("Switching back to the original must remove the stage preview.")
	if opening_rects != _background_rects(background):
		_errors.append("The background modal moved when the preview loaded at %s." % window)

	var settings_scroll: ScrollContainer = background.body.get_child(0).get_child(1)
	background._description.grab_focus()
	await _settle()
	var outline: Rect2 = background._description.get_global_rect().grow(2.0)
	var scrollbar: VScrollBar = settings_scroll.get_v_scroll_bar()
	if not settings_scroll.get_global_rect().encloses(outline) or outline.intersects(scrollbar.get_global_rect()):
		_errors.append("The background description focus outline overlaps the clip or scrollbar.")

	settings_scroll.ensure_control_visible(background._generate)
	await _settle()
	var generate_rect: Rect2 = background._generate.get_global_rect()
	if settings_scroll.get_h_scroll_bar().visible or not settings_scroll.get_global_rect().encloses(generate_rect):
		_errors.append("The background generate button does not fit after scrolling down.")
	var generate_requests: Array[Dictionary] = []
	background.generate_requested.connect(generate_requests.append)
	_click(background._generate)
	if generate_requests.size() != 1:
		_errors.append("The background generate button is unreachable at %s." % window)
	elif generate_requests[0].reference != {"kind": "none"}:
		_errors.append("Previewing a character must not make it a generation reference.")
	background._reference._options.get_popup().index_pressed.emit(1)
	background._generate.pressed.emit()
	if generate_requests.back().reference != inventory.style_references[0]:
		_errors.append("The explicitly selected reference must reach the single background request.")
	var generating_rects := _background_rects(background)
	background.set_status("正在生成 · 已用时 5 秒", true)
	await _settle()
	inventory["candidates"] = [{"id": "generated", "reference_kind": "background"}]
	background.show_inventory(inventory, "generated")
	background.set_status("本轮生成 1 张候选")
	await _settle()
	if generating_rects != _background_rects(background) or background._selected_candidate() != "generated":
		_errors.append("The background modal did not display the new candidate in place at %s." % window)
	background.free()


func _check_apply_portraits(spec: Dictionary) -> void:
	var assets := AssetsPage.new()
	assets.theme = ThemeRegistry.build_godot_theme(spec)
	root.add_child(assets)
	assets.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	var requests := []
	assets.rebuild_requested.connect(func() -> void: requests.append(true))
	assets.match_requested.connect(requests.append)
	var outfit := {"id": "youth", "pending": 2, "used": true}
	var inventory := {"project_id": "probe", "backend": "debug", "characters": [
		{"id": "first", "variants": [{"id": "default", "has_reference": true, "gaps": ["sad"], "full_grid": [
			{"expression": "happy", "used": true, "state": "gen"},
			{"expression": "sad", "used": true, "state": "missing"},
		]}]},
		{"id": "second", "variants": [{"id": "default"}, outfit]},
	]}
	assets.set_portraits(inventory)
	assets.set_media({"backgrounds": [{"location": "inn"}], "music": {"sfx": [{"tag": "wind"}]}})
	assets.finish_loading()
	await _settle()
	var quick: OptionButton = assets.gen_btn.get_parent().get_child(0)
	if quick.text != "批量勾选" or quick.get_item_text(1) != "缺失表情 (1)" or quick.global_position.y != assets.gen_btn.global_position.y:
		_errors.append("Batch selection and generation should share one row with a gap count.")
	var generated := []
	assets.generate_requested.connect(func(_cid, _variant, items, _fill): generated.append(items))
	quick.get_popup().index_pressed.emit(1)
	await _settle()
	if assets._picked_list() != ["sad"] or not generated.is_empty():
		_errors.append("Picking missing expressions must only select the gaps, without submitting.")
	await _check_reachable(assets.gen_btn, "Generate selected expressions")
	_click(assets.gen_btn)
	if generated != [["sad"]]:
		_errors.append("Batch generation must submit exactly the selected expressions.")
	_click(assets.rebuild_btn)
	if requests.size() != 1 or assets.rebuild_btn.text != "重新应用素材 · 2":
		_errors.append("Changes in another character's outfit should apply directly.")
	outfit.pending = 0
	assets.set_portraits(inventory)
	for step in [["portrait", 0], ["portrait", 1], ["background", 1], ["music", 1]]:
		var scope: String = step[0]
		var index: int = step[1]
		assets.select_subpage(scope)
		await _settle()
		var button: UIButton = assets.match_btn
		if not is_instance_valid(button) or not root.get_visible_rect().encloses(button.get_global_rect()):
			_errors.append("Library match button missing or clipped on " + scope)
			break
		var before := requests.size()
		_click(button)
		await _settle()
		if assets.modal_layer.get_child_count() != 1 or requests.size() != before:
			_errors.append("Matching should wait for confirmation on " + scope)
			break
		var dialog: UIModal = assets.modal_layer.get_child(0)
		_check_button(dialog, dialog.footer.get_child(index))
		_click(dialog.footer.get_child(index))
		await _settle()
		if requests.size() != before + index or (index == 1 and requests.back() != scope):
			_errors.append("Incorrect library match scope on " + scope)
		if index == 0:
			root.size = Vector2i(800, 650)
	assets.set_coverage({"has_project_libraries": false})
	assets.open_library_requested.connect(func() -> void: requests.append("choose"))
	for scope in ["portrait", "background", "music"]:
		assets.select_subpage(scope)
		await _settle()
		_click(assets.match_btn)
		await _settle()
		var dialog: UIModal = assets.modal_layer.get_child(0)
		if "未加入扩展库" not in dialog.subtitle_text:
			_errors.append("Missing empty library notice on " + scope)
		var choose := dialog.footer.get_child(1)
		_check_button(dialog, choose)
		var before := requests.size()
		_click(choose)
		await _settle()
		if requests.size() != before + 1 or requests.back() != "choose":
			_errors.append("Choosing a library should not rematch assets on " + scope)
	assets.select_subpage("cg")
	if is_instance_valid(assets.match_btn):
		_errors.append("CGs should keep their own apply action.")
	root.size = Vector2i(1280, 780)
	assets.free()


func _switch_portrait_tab(assets: AssetsPage, label: String) -> void:
	for button in assets.inspector_modal.find_children("*", "Button", true, false):
		if button.text == label:
			await _check_reachable(button, label)
			_click(button)
			await _settle()
			return
	_errors.append("Missing portrait tab: " + label)


func _check_portrait_search(spec: Dictionary) -> void:
	var assets := AssetsPage.new()
	assets.theme = ThemeRegistry.build_godot_theme(spec)
	root.add_child(assets)
	assets.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	var portrait := {"id": "lin", "name": "林黛玉", "variants": [{"id": "default"}]}
	var inventory := {"project_id": "probe", "title": "红楼梦", "characters": [portrait]}
	var requests: Array[Dictionary] = []
	assets.variant_candidates_debug_requested.connect(func(_cid: String, params: Dictionary) -> void:
		requests.append(params)
	)
	assets.set_portraits(inventory)
	assets.finish_loading()
	assets.open_inspector_for_expression("neutral")
	await _settle()
	if assets._insp_gen_btn.is_visible_in_tree() or assets._insp_search_query.text != "红楼梦 林黛玉 立绘" or not requests.is_empty():
		_errors.append("Search should prefill the book and character and wait for a click.")
	await _check_reachable(assets._insp_search_btn, "Portrait search")
	assets._insp_search_query.text = "林黛玉 立绘"
	_click(assets._insp_search_btn)
	if requests != [{"source": "360", "variant": "default", "expression": "neutral", "query": "林黛玉 立绘", "confirmed": true}]:
		_errors.append("Search without an image backend should submit only the edited keywords and scope.")
	assets._insp_search_source.select(1)
	assets._insp_search_source.item_selected.emit(1)
	if assets._insp_search_query.text != "林黛玉 立绘" or not "Bangumi" in assets._insp_search_hint.text or requests.size() != 1:
		_errors.append("Switching providers should keep the custom query and require a new click.")
	_click(assets._insp_search_btn)
	if requests.back().get("source") != "bangumi":
		_errors.append("Search should send the selected source.")
	assets.update_candidate_progress("probe", "lin", "default", "neutral", 0.0, "搜索中")
	if not assets._insp_search_btn.disabled:
		_errors.append("Another portrait search was allowed during a pending request.")
	assets.clear_candidate_progress("")
	var source := "https://example.org/portrait"
	assets.update_candidate_metadata("lin", [{"id": "web-1_0", "source_url": source}, {"id": "web-1_1", "source_url": source}])
	if assets._inspector_candidates()[0].id != "web-1_0":
		_errors.append("The first search thumbnail should be the highest ranked result.")
	assets.set_candidate_image("lin", "web-1_0", GradientTexture2D.new())
	assets.notify_candidates_finished("lin", "default", "neutral", "", "web-1_0")
	await _settle()
	if not assets._insp_source_btn.visible or assets._insp_source_btn.tooltip_text != source or assets._insp_adopt_btn.disabled:
		_errors.append("The web portrait should display its source and allow explicit adoption.")
	root.size = Vector2i(800, 650)
	await _settle()
	await _check_reachable(assets._insp_search_btn, "Compact portrait search")
	await _check_reachable(assets._insp_source_btn, "Compact portrait source")
	await _check_reachable(assets._insp_adopt_btn, "Compact portrait adoption")
	if not assets._insp_redraw_btn.disabled:
		_errors.append("Redrawing a web image needs an image backend.")
	if "费用未知" not in assets._insp_count.text:
		_errors.append("An unpriced portrait must not show a fixed price.")
	inventory.backend = "comfyui"
	inventory.image_unit_price = 0.32
	assets.set_portraits(inventory)
	await _settle()
	await _switch_portrait_tab(assets, "API 生成")
	assets._insp_count.select(1)
	if "0.6400" not in assets._insp_count.text:
		_errors.append("A refreshed portrait inspector must quote the selected image count.")
	if assets._insp_search_btn.is_visible_in_tree() or assets._insp_search_query.is_visible_in_tree():
		_errors.append("Search controls should be hidden on the generation tab.")
	var description: TextEdit = assets.inspector_modal.find_children("*", "TextEdit", true, false)[0]
	description.text = "素色长裙"
	for picker in assets.inspector_modal.find_children("*", "OptionButton", true, false):
		if picker.text == "不附加画风":
			await _check_reachable(picker, "Portrait style")
			for index in picker.item_count:
				if picker.get_item_text(index) in ["油画", "黑白素描"]:
					picker.get_popup().index_pressed.emit(index)
	await _switch_portrait_tab(assets, "联网搜索")
	if assets._insp_search_query.text != "林黛玉 立绘" or description.is_visible_in_tree() or assets._insp_redraw_btn.is_visible_in_tree():
		_errors.append("Search should preserve the edited keywords and hide API controls.")
	await _switch_portrait_tab(assets, "API 生成")
	await _check_reachable(assets._insp_redraw_btn, "Compact web image redraw")
	for index in [0, 1]:
		_click(assets._insp_redraw_btn)
		await _settle()
		var dialog := assets.inspector_modal.get_child(-1) as UIModal
		if dialog == null or requests.size() != 2:
			_errors.append("A new confirmation is required before sending the web image.")
			break
		_check_button(dialog, dialog.footer.get_child(index))
		_click(dialog.footer.get_child(index))
		await _settle()
	if requests.size() != 3 or requests.back().get("reference") != {"kind": "web", "id": "web-1_0", "purpose": "identity", "confirmed": true}:
		_errors.append("A confirmed redraw should use the scoped local web candidate.")
	if requests.back().get("count") != 2:
		_errors.append("A confirmed redraw must submit the quoted count.")
	if requests.back().get("prompt") != "素色长裙" or requests.back().get("style_override") != "黑白素描" or requests.back().has("query"):
		_errors.append("Redraw must keep the description and only the last selected style across tabs.")
	var path := "user://portrait_probe.png"
	var sample := Image.create_empty(16, 24, false, Image.FORMAT_RGBA8)
	sample.fill(Color.DARK_CYAN)
	sample.save_png(path)
	for picker in assets.inspector_modal.find_children("*", "VBoxContainer", true, false):
		if picker.get_script() == preload("res://scripts/workshop/image_reference_picker.gd"):
			picker._load_local(path)
	DirAccess.remove_absolute(ProjectSettings.globalize_path(path))
	await _settle()
	for button in assets.inspector_modal.find_children("*", "Button", true, false):
		if button.text == "保留人物形象" and button.is_visible_in_tree():
			await _check_reachable(button, "Local identity mode")
			_click(button)
			await _settle()
	await _check_reachable(assets._insp_gen_btn, "Local identity redraw")
	_click(assets._insp_gen_btn)
	await _settle()
	var local_dialog := assets.inspector_modal.get_child(-1) as UIModal
	if local_dialog == null or requests.size() != 3:
		_errors.append("A local identity image must require a separate confirmation.")
	else:
		_click(local_dialog.footer.get_child(1))
		await _settle()
		var ref: Dictionary = requests.back().get("reference", {})
		if ref.get("kind") != "file" or ref.get("purpose") != "identity" or not ref.get("confirmed") or not ref.get("image"):
			_errors.append("A confirmed local redraw must send the chosen file as identity.")
	inventory.local_only = true
	assets.set_portraits(inventory)
	if not assets._insp_search_btn.disabled:
		_errors.append("Local-only projects must disable portrait search.")
	assets.open_inspector_for_expression("happy")
	await _settle()
	if not assets._insp_gen_btn.is_visible_in_tree() or not assets._insp_gen_btn.disabled:
		_errors.append("Expression generation should wait for a master.")
	await _switch_portrait_tab(assets, "联网搜索")
	inventory.local_only = false
	assets.set_portraits(inventory)
	if not assets._insp_search_btn.disabled:
		_errors.append("Expression search should wait for a master.")
	var ready: Dictionary = inventory.duplicate(true)
	ready.characters[0].variants[0].has_reference = true
	ready.characters[0].variants[0].reference_sha256 = "old"
	assets.set_portraits(ready)
	await _settle()
	await _check_reachable(assets._insp_search_btn, "Compact expression search")
	_click(assets._insp_search_btn)
	if requests.back() != {"source": "360", "variant": "default", "expression": "happy", "query": "红楼梦 林黛玉 开心 立绘", "confirmed": true}:
		_errors.append("Expression search must use the active expression and only the visible keywords.")
	await _switch_portrait_tab(assets, "API 生成")
	await _check_reachable(assets._insp_gen_btn, "Compact expression generation")
	_click(assets._insp_gen_btn)
	if requests.back().get("expression") != "happy" or requests.back().has("query") or requests.back().has("style_override"):
		_errors.append("Expression generation must use the master without search or style overrides.")
	assets.set_preview_image("lin", "default", "happy", GradientTexture2D.new())
	var updated: Dictionary = ready.duplicate(true)
	updated.characters[0].variants[0].reference_sha256 = "new"
	assets.set_portraits(updated)
	assets.update_candidate_metadata("lin", [
		{"id": "late", "expression": "happy", "reference_sha256": "old"},
		{"id": "current", "expression": "happy", "reference_sha256": "new"},
	])
	assets.set_candidate_image("lin", "late", GradientTexture2D.new())
	assets.notify_candidates_finished("lin", "default", "happy", "", "late")
	if assets.has_preview_image("lin", "default", "happy") or assets._insp_ptr.texture != null:
		_errors.append("Changing the master should clear old previews and ignore late results.")
	if assets._inspector_candidates().size() != 1 or assets._inspector_candidates()[0].id != "current":
		_errors.append("The inspector should list only candidates for this master.")
	if assets._insp_facing.visible:
		_errors.append("Expressions inherit the master orientation.")
	var directions := []
	assets.portrait_facing_requested.connect(func(cid: String, vid: String, facing: String, sha: String) -> void:
		directions.append([cid, vid, facing, sha])
	)
	var cell := {"expression": "neutral", "has_local": true}
	updated.characters[0].variants[0].full_grid = [cell]
	updated.characters[0].variants[0].grid = [cell]
	assets.set_portraits(updated)
	assets.open_inspector_for_expression("neutral")
	await _settle()
	await _check_reachable(assets._insp_facing, "Master orientation")
	assets._insp_facing.item_selected.emit(1)
	assets._insp_facing.item_selected.emit(0)
	if directions != [["lin", "default", "left", "new"]]:
		_errors.append("Orientation must target the visible master once and include its digest.")
	assets.set_inspector_busy(false, "Failed")
	if assets._insp_facing.selected != 0 or assets._insp_facing.disabled:
		_errors.append("A rejected edit must restore the saved orientation.")
	assets.free()


func _check_exploration_map_form(spec: Dictionary) -> void:
	var sample := Image.create_empty(16, 16, false, Image.FORMAT_RGBA8)
	sample.fill(Color.TRANSPARENT)
	if StudioDaemonClient._decode_image(sample.save_png_to_buffer(), true, true) != null:
		_errors.append("A fully transparent map was accepted as a visible preview.")
	sample.fill(Color.DARK_GRAY)
	if StudioDaemonClient._decode_image(sample.save_png_to_buffer(), true, true) == null:
		_errors.append("A visible map was rejected by the preview decoder.")
	root.size = Vector2i(1280, 780)
	var assets := AssetsPage.new()
	assets.theme = ThemeRegistry.build_godot_theme(spec)
	root.add_child(assets)
	assets.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	assets.set_project("layout_probe")
	for label in assets.nav_row.find_children("*", "Label", true, false):
		if label.text == "探索地图":
			_errors.append("The unpublished exploration workspace appeared in asset navigation.")
	var opened: Array[Control] = []
	assets.exploration_map_ready.connect(opened.append)
	assets.select_subpage("exploration_map")
	if not opened.is_empty():
		_errors.append("The map workspace loaded before the asset coverage was ready.")
	assets.set_coverage({"pack_ready": true})
	assets.finish_loading("coverage")
	var editor: ExplorationMapInspector = assets.exploration_map_workspace()
	if editor == null or editor.get_parent() != assets.body_box or opened.size() != 1:
		_errors.append("The map workspace did not open directly inside the assets page.")
		assets.free()
		return
	var locations: Array[Dictionary] = []
	for index in range(16):
		locations.append({"id": "loc_%d" % index, "name": "客栈后门与渡口之间的长地名 %d" % index})
	var texture := GradientTexture2D.new()
	texture.width = 640
	texture.height = 400
	editor.show_map({"catalog": locations, "locations": locations, "sha256": "layout", "style": "水墨"}, texture)
	var requests: Array[Dictionary] = []
	editor.generate_requested.connect(requests.append)
	var viewed: Array[Texture2D] = []
	editor.image_requested.connect(func(_title: String, image: Texture2D, _background: String) -> void:
		viewed.append(image)
	)
	editor._select_none.pressed.emit()
	if not editor._generate.disabled:
		_errors.append("The map generate button allows an empty selection.")
	editor._location_checks["loc_0"].set_pressed_no_signal(true)
	editor._invert.pressed.emit()
	if editor._location_checks["loc_0"].button_pressed or not editor._location_checks["loc_15"].button_pressed:
		_errors.append("The map invert action did not invert the whole catalog.")
	editor._select_all.pressed.emit()
	if editor._generate.disabled:
		_errors.append("Selecting more than 12 map locations still prevents generation.")
	if editor._reference._file_button.text != "本体图片":
		_errors.append("The map reference button has the wrong label.")

	for window in [Vector2i(1280, 780), Vector2i(800, 650)]:
		root.size = window
		await _settle()
		var scroll: ScrollContainer = editor._settings_scroll
		var layout: ScrollContainer = editor._layout_scroll
		var settings_bounds: Rect2 = scroll.get_global_rect()
		var left: Rect2 = editor._left_panel.get_global_rect()
		var right: Rect2 = editor._right_panel.get_global_rect()
		if window.x > 1000 and (right.position.x < left.end.x or not is_equal_approx(right.position.y, left.position.y)):
			_errors.append("Desktop map panels are misaligned or overlap.")
		if window.x < 1000 and (right.position.y < left.end.y or not is_equal_approx(right.position.x, left.position.x)):
			_errors.append("Narrow map panels are misaligned or overlap.")
		var last_location: CheckBox = editor._location_checks["loc_15"]
		scroll.ensure_control_visible(last_location)
		layout.ensure_control_visible(last_location)
		await _settle()
		if not settings_bounds.grow(1.0).encloses(last_location.get_global_rect()):
			_errors.append("The last map location is clipped after scrolling at %s." % window)
		var fields: Array[TextEdit] = [editor._style, editor._geography]
		for field in fields:
			field.grab_focus()
			await _settle()
			var outline: Rect2 = field.get_global_rect().grow(2.0)
			var bar: VScrollBar = scroll.get_v_scroll_bar()
			if outline.position.x < settings_bounds.position.x or outline.end.x > settings_bounds.end.x:
				_errors.append("The map input outline is clipped at %s." % window)
			if bar.visible and outline.intersects(bar.get_global_rect()):
				_errors.append("The map input outline overlaps the scrollbar at %s." % window)
		var field_rect: Rect2 = fields[0].get_global_rect()
		if not is_equal_approx(field_rect.position.x, fields[1].get_global_rect().position.x) or not is_equal_approx(field_rect.size.x, fields[1].size.x):
			_errors.append("The map form fields do not align at %s." % window)
		layout.ensure_control_visible(editor._generate)
		await _settle()
		if not layout.get_global_rect().grow(1.0).encloses(editor._generate.get_global_rect()):
			_errors.append("The map generate button is clipped at %s." % window)
		_click(editor._generate)
		layout.ensure_control_visible(editor._apply)
		await _settle()
		var apply: Rect2 = editor._apply.get_global_rect()
		var preview: Rect2 = editor._preview.get_global_rect()
		if not layout.get_global_rect().grow(1.0).encloses(apply) or apply.position.y < preview.end.y:
			_errors.append("Apply is clipped or overlaps the map preview at %s." % window)
		if layout.get_h_scroll_bar().visible or scroll.get_h_scroll_bar().visible:
			_errors.append("The exploration map workspace scrolls horizontally at %s." % window)
		if not preview.grow(1.0).encloses(editor._canvas.get_global_rect()):
			_errors.append("The map artwork exceeds its preview bounds at %s." % window)
	if requests.size() != 2 or requests[0]["location_ids"].size() != 16:
		_errors.append("The map generate button did not submit all locations at both window sizes.")
	editor._layout_scroll.ensure_control_visible(editor._canvas)
	await _settle()
	_click(editor._canvas)
	if viewed != [texture] or not editor._positions.is_empty():
		_errors.append("Normal map clicks should open the image viewer without placing a marker.")

	editor._calibration_btn.pressed.emit()
	await _settle()
	editor._calibration_list.select(0, false)
	editor._calibration_list.select(1, false)
	editor._layout_scroll.ensure_control_visible(editor._canvas)
	await _settle()
	_click(editor._canvas)
	if editor._positions.size() != 2 or editor._positions["loc_0"] != editor._positions["loc_1"]:
		_errors.append("The two selected locations did not share the calibrated point.")
	editor._calibration_btn.pressed.emit()
	var draft: Dictionary = editor._positions.duplicate(true)
	editor._geography.text = "校门在南边"
	assets.select_subpage("background")
	var cg := {"kind": "cg", "location": "cg.bridge", "name": "断桥", "cast": [
		{"id": "a", "name": "沈青崖", "ready": true},
		{"id": "b", "name": "苏映雪", "variant": "cloak", "outfit_label": "披风", "ready": true},
		{"id": "c", "name": "金刀门主", "ready": false},
	]}
	assets.set_media({"backgrounds": [{"location": "inn"}, {"location": "lake"}, {"location": "gate", "locked": true}], "illustrations": [cg]})
	var batches: Array = []
	assets.background_batch_requested.connect(batches.append)
	var checks := assets._media.find_children("*", "CheckBox", true, false)
	if checks.size() != 3 or not checks[2].disabled:
		_errors.append("Background selection must exclude locked locations.")
	else:
		checks[0].button_pressed = true
		checks[1].button_pressed = true
		for button in assets._media.find_children("*", "Button", true, false):
			if button.text.begins_with("批量生成") and not button.disabled:
				button.pressed.emit()
		if batches != [["inn", "lake"]]:
			_errors.append("Background batch lost selected locations.")
	if editor.is_visible_in_tree():
		_errors.append("The map workspace overlays another asset subpage.")
	for label in assets._media.find_children("*", "Label", true, false):
		if label.text == cg.name:
			_errors.append("CGs must not appear in the background list.")
	assets.select_subpage("cg")
	var selected: Array = []
	assets.background_editor_requested.connect(func(key: String, _title: String) -> void: selected.append(key))
	for button in assets._media.find_children("*", "Button", true, false):
		if button.text == "查看 / 生成":
			button.pressed.emit()
	if selected != [cg.location]:
		_errors.append("The CG tab must open only CG assets.")
	var inspector := BackgroundInspector.new("layout_probe", cg.location, cg.name)
	root.add_child(inspector)
	inspector.open()
	var previews := []
	inspector.style_reference_preview_requested.connect(func(choice: Dictionary, _rev: int, _check: Control) -> void:
		previews.append(choice.get("variant"))
	)
	inspector.show_inventory(cg)
	await _settle()
	if previews != ["default", "cloak"] or "披风" not in inspector._cast.get_child(1).text:
		_errors.append("CG thumbnails must match each character's scene outfit.")
	var cg_requests: Array = []
	inspector.generate_requested.connect(cg_requests.append)
	inspector._generate.pressed.emit()
	inspector._cast.get_child(0).button_pressed = false
	inspector._generate.pressed.emit()
	if cg_requests[0].reference != {"kind": "cast", "ids": ["a", "b"]} or cg_requests[1].reference.ids != ["b"]:
		_errors.append("CG generation must send the selected cast in order.")
	if not inspector._cast.get_child(2).disabled or inspector._mode.visible:
		_errors.append("CG preview must exclude missing portraits and stage overlays.")
	inspector.free()
	var item := BackgroundInspector.new("layout_probe", "item.medal", "勋章")
	root.add_child(item)
	item.show_inventory({"style_references": [{"kind": "portrait", "id": "a"}]})
	item.show_preview(texture, texture, item._revision)
	if item._mode.visible or item._frame.texture != texture or item._reference.selection() != {"kind": "none"}:
		_errors.append("Item previews must preserve the original artwork and default to no reference.")
	item.free()
	assets.select_subpage("exploration_map")
	if assets.exploration_map_workspace() != editor or opened.size() != 1:
		_errors.append("Switching asset tabs rebuilt the map workspace.")
	if editor._positions != draft or editor._geography.text != "校门在南边":
		_errors.append("Switching asset tabs lost map form edits.")
	editor.show_map({"catalog": locations, "locations": locations, "sha256": "layout",
		"revision": "probe", "suggestions": [{"name": "客栈", "ids": ["loc_1", "loc_2"]}]}, texture)
	editor._search.text = "长地名 15"
	editor._search.text_changed.emit(editor._search.text)
	if editor._calibration_list.item_count != 1 or editor._calibration_list.get_item_metadata(0)["id"] != "loc_15":
		_errors.append("Filtering map calibration changed the selected landmark ID.")
	editor._select_locations("none")
	if not editor._location_checks["loc_1"].button_pressed or editor._location_checks["loc_15"].button_pressed:
		_errors.append("Map search changed the selection outside its results.")
	var edits: Array = []
	editor.organize_requested.connect(edits.append)
	editor.organizer_opened.connect(assets.modal_layer.add_child)
	editor._organize.pressed.emit()
	for button in assets.modal_layer.find_children("*", "Button", true, false):
		if button.text.begins_with("确认共用地标"):
			button.pressed.emit()
			break
	if edits.size() != 1 or edits[0].action != "merge" or edits[0].location_ids != ["loc_1", "loc_2"]:
		_errors.append("Map organizer lost its suggested group.")
	editor.show_map({
		"catalog": locations, "locations": locations, "sha256": "other", "style": "水墨",
	}, texture)
	if not editor._positions.is_empty():
		_errors.append("A new map inherited marker coordinates from another image.")
	var applied := {"catalog": locations, "locations": locations, "sha256": "layout", "applied": true}
	editor.show_map(applied, texture)
	if editor._positions != draft:
		_errors.append("Switching back to the selected map lost an unsaved calibration.")
	editor.mark_applied("layout")
	editor.show_map(applied, texture)
	if not editor._positions.is_empty():
		_errors.append("Applying the map did not refresh the calibration from saved data.")
	var updated_catalog: Array = locations.duplicate()
	updated_catalog.append({"id": "loc_new", "name": "新地点"})
	editor._location_checks["loc_0"].set_pressed_no_signal(false)
	var reference := {"kind": "background", "id": "loc_0", "label": "旧背景"}
	applied["style_references"] = [reference]
	editor.show_map(applied, texture)
	editor._reference._options.select(2)
	applied["catalog"] = updated_catalog
	applied["style_references"] = [
		{"kind": "background", "id": "loc_new", "label": "新背景"},
		reference,
	]
	editor.show_map(applied, texture)
	if not editor._location_checks.has("loc_new") or editor._location_checks["loc_0"].button_pressed:
		_errors.append("Refreshing the map catalog did not preserve the existing location selection.")
	if editor._reference._options.item_count != 4 or editor._reference.selection() != reference:
		_errors.append("Refreshing the map references did not preserve the selected image.")
	assets.set_project("another_project")
	assets.set_coverage({"pack_ready": false})
	assets.finish_loading("coverage")
	if assets.exploration_map_workspace() != null or assets._source_action == null:
		_errors.append("Switching to a project without a story package retained the previous map.")
	assets.free()


func _check_reachable(control: Control, label: String) -> void:
	var ancestor: Node = control.get_parent()
	while ancestor is Control:
		if ancestor is ScrollContainer:
			ancestor.ensure_control_visible(control)
			await process_frame
		ancestor = ancestor.get_parent()
	var rect: Rect2 = control.get_global_rect()
	if not control.is_visible_in_tree() or not root.get_visible_rect().grow(1.0).encloses(rect):
		_errors.append("%s exceeds the viewport: %s" % [label, rect])
	ancestor = control.get_parent()
	while ancestor is Control:
		if ancestor.clip_contents and not ancestor.get_global_rect().grow(1.0).encloses(rect):
			_errors.append("%s remains clipped after scrolling: %s" % [label, rect])
			break
		ancestor = ancestor.get_parent()


func _check_direction_controls(panel: StoryboardPanel) -> void:
	var overview := {"chapters":[{"id":"chapter-1", "index":0, "title":"第一章"}],
		"scenes":[{"scene_id":"s1", "chapter_id":"chapter-1", "title":"会面",
			"exploration_candidates":[{"after_segment_id":"p1.s1"}]}],
		"vocab":{"music_tags":["warm"]}}
	var line := {"segment_id":"p1.s1", "text":"一句。两句。",
		"sentences":["一句。", "一条较长的旁白，".repeat(15) + "两句。"],
		"effective_value":{"block_type":"narration"},
		"beats":[{"at_sentence":1, "kind":"accent"}],
		"music_cues":[{"at_sentence":1, "action":"stop"}]}
	var detail := {"segments":[{"segment_id":"p0.s1", "text":"起。", "sentences":[],
		"effective_value":{"block_type":"dialogue", "speaker":"a", "target":"b"}}, line]}
	var edits: Array[Dictionary] = []
	var collect := func(edit: Dictionary) -> void: edits.append(edit)
	panel.override_submitted.connect(collect)
	panel.set_scenes_overview(overview, true)
	if panel._exploration_button.visible or panel._exploration_details.visible:
		_errors.append("Existing candidates should not expose exploration editing.")
	panel.set_scene_detail(detail)
	if panel._beat_opt.is_item_disabled(3) or not panel._beat_opt.is_item_disabled(4) or panel._music_line.visible:
		_errors.append("An addressed dialogue should offer listener focus with no sentence submenu.")
	panel._on_segment_idx_selected(1)
	panel._music_line.get_popup().index_pressed.emit(1)
	await _settle()
	if panel._music_line.selected != 1 or panel._music_opt.selected != 1 or not panel._beat_opt.is_item_disabled(3) or not panel._beat_opt.get_item_text(0).contains("单独呈现"):
		_errors.append("Switching sentences did not select the corresponding music and direction.")
	for field in [panel._music_line, panel._beat_opt, panel._beat_apply]:
		await _check_reachable(field, "Storyboard " + field.text)
	panel._beat_opt.get_popup().index_pressed.emit(2)
	_click(panel._beat_apply)
	var beat := {"op":"set_scene_beat", "anchor":{"segment":"p1.s1"}, "value":{"at_sentence":1, "kind":"accent"}}
	if edits != [beat]:
		_errors.append("Unexpected beat payload: %s" % str(edits))
	line.beats = [{"at_sentence":1, "kind":"accent"}]
	line.overrides = [beat]
	panel.set_scenes_overview(overview, true)
	panel.set_scene_detail(detail)
	if panel._cur_seg_id != "p1.s1" or panel._music_line.selected != 1 or panel._beat_opt.selected != 2:
		_errors.append("Rebuilding the form lost the edited segment, sentence or manual accent.")
	panel._music_opt.get_popup().index_pressed.emit(0)
	await _check_reachable(panel._music_apply, "Storyboard music save")
	_click(panel._music_apply)
	var music := {"op":"set_music_cue", "anchor":{"segment":"p1.s1"}, "value":{"at_sentence":1, "action":"keep"}}
	if edits.size() != 2 or edits.back() != music:
		_errors.append("Music save and performance save used different sentence anchors.")
	panel.set_scene_detail(detail)
	if panel._cur_seg_id != "p1.s1" or panel._music_line.selected != 1:
		_errors.append("An independent detail refresh lost the sentence cursor.")
	panel._beat_opt.get_popup().index_pressed.emit(0)
	await _check_reachable(panel._beat_apply, "Restore automatic direction")
	_click(panel._beat_apply)
	var automatic := beat.duplicate(true)
	automatic.value.kind = "auto"
	if edits.back() != automatic:
		_errors.append("Restoring automatic direction targeted the wrong sentence.")
	line.beats = []
	line.overrides = [beat, automatic]
	panel.set_scene_detail(detail)
	if panel._beat_opt.selected != 0 or not panel._beat_opt.get_item_text(0).contains("常规呈现"):
		_errors.append("The restored automatic direction still shows the previous accent.")
	panel._beat_opt.get_popup().index_pressed.emit(4)
	_click(panel._beat_apply)
	if panel._beat_opt.is_item_disabled(4) or edits.back().value != {"kind":"center", "at_sentence":1}:
		_errors.append("Full-screen narration must target the selected sentence.")
	panel.set_busy(true)
	if not panel._beat_apply.disabled or not panel._beat_opt.disabled:
		_errors.append("Beat controls remained active during a rebuild.")
	panel.set_busy(false)
	panel._on_segment_idx_selected(0)
	panel._beat_opt.get_popup().index_pressed.emit(3)
	await process_frame
	await process_frame
	await _check_reachable(panel._beat_apply, "Apply listener focus")
	_click(panel._beat_apply)
	var listener := {"op":"set_scene_beat", "anchor":{"segment":"p0.s1"}, "value":{"at_sentence":0, "kind":"listener"}}
	if edits.back() != listener:
		_errors.append("Setting listener focus targeted the wrong dialogue.")
	panel.override_submitted.disconnect(collect)


func _check_review_navigation(panel: StoryboardPanel) -> void:
	var members := []
	for i in range(150):
		members.append({"id": str(i), "type": "speaker", "text": "缺少说话人 · 第 %d 句" % i,
			"ref": {"scene_id": "s2", "segment_id": "p%d.s1" % i}})
	panel.set_characters_catalog([{"id":"actor", "display_name":"角色"}])
	panel.set_stage_inbox([{"type": "speaker", "group": true, "members": members}])
	panel.set_scenes_overview({"chapters":[{"id":"a", "index":0}, {"id":"b", "index":1}],
		"scenes":[{"scene_id":"s1", "chapter_id":"a"}, {"scene_id":"s2", "chapter_id":"b"}]}, true, 0)
	await _settle()
	await _check_reachable(panel._review_picker, "Compact review picker")
	if panel._review_picker.item_count != 150 or panel._inbox_panel.size.y > UITheme.px(85):
		_errors.append("Grouped reviews should use one row with all members selectable.")
	panel._review_picker.get_popup().index_pressed.emit(149)
	var segments := []
	for i in range(150):
		segments.append({"segment_id":"p%d.s1" % i, "text":"你好。", "effective_value":{"block_type":"dialogue"}})
	panel.set_scene_detail({"segments": segments})
	await _settle()
	if panel._chapter_id != "b" or panel._cur_seg_id != "p149.s1" or panel._review_done.disabled:
		_errors.append("Grouped review failed to locate a specific line across chapters.")
	if panel._seg_box.get_parent().scroll_vertical <= 0:
		_errors.append("Located line was not scrolled into view.")
	var fixes := []
	var record := func(batch: Array) -> void: fixes.append(batch[0])
	panel.overrides_batch_submitted.connect(record)
	panel.speaker_opt.select(1)
	panel.apply_seg_btn.pressed.emit()
	panel.speaker_opt.select(0)
	panel.apply_seg_btn.pressed.emit()
	panel.overrides_batch_submitted.disconnect(record)
	if fixes != [{"op":"set_speaker","anchor":{"segment":"p149.s1"},"value":"actor"},
			{"op":"set_block_type","anchor":{"segment":"p149.s1"},"value":"narration"}]:
		_errors.append("Quick fix targeted the wrong line.")
	var resolved := []
	var dismiss := func(id: String, action: String, _item: Dictionary) -> void: resolved.append([id, action])
	panel.inbox_action_requested.connect(dismiss)
	panel._review_done.pressed.emit()
	panel.inbox_action_requested.disconnect(dismiss)
	if resolved != [["149", "dismiss"]]:
		_errors.append("Review action must only dismiss the selected member.")
	members.pop_back()
	panel.set_stage_inbox([{"type":"speaker", "group":true, "members":members}])
	panel._review_picker.get_parent().get_child(1).pressed.emit()
	if panel._cur_seg_id != "p148.s1":
		_errors.append("After resolving a review the cursor should stay in context.")
	panel.reset_project()


func _check_import_transition() -> void:
	var wizard := StudioImportDialog.new()
	root.add_child(wizard)
	wizard.open_modal()
	await _settle()
	var before := wizard.title_edit.global_position
	UITheme.reduce_motion = false
	wizard._toggle_advanced()
	await wizard._advanced_tween.finished
	wizard._toggle_advanced()
	await wizard._advanced_tween.finished
	await _settle()
	if wizard.title_edit.global_position != before:
		_errors.append("Closing advanced options did not restore the original form position.")
	wizard._load_sample()
	await _settle()
	wizard._toggle_advanced()
	wizard._toggle_advanced()
	wizard._toggle_advanced()
	await wizard._advanced_tween.finished
	await _settle()
	if not wizard._advanced_box.visible or wizard.lib_dir_edit.get_global_rect().end.y > wizard._body_scroll.get_global_rect().end.y + 1:
		_errors.append("Reopening advanced options after switching to paste left fields offscreen.")
	UITheme.reduce_motion = true
	wizard.free()
	var edit := StudioImportDialog.new({
		"title": "海上记录", "quality_tier": "fast", "adaptation_mode": "faithful",
		"chapter_mode": "length", "chapter_target_chars": 2531, "custom_chapter_patterns": [],
		"sentence_max_chars": 89, "pov_hint": "third_person", "encoding": "utf-8",
		"library_dirs": ["art"], "copy_required": true,
	})
	root.add_child(edit)
	edit.open_modal()
	await _settle()
	if edit.mode_tabs.visible or not edit.build_payload().is_empty() or edit.chapter_target.value != 2531:
		_errors.append("Opening project settings must preserve the current import parameters.")
	edit.quality_opt.select(2)
	if edit.build_payload() != {"quality_tier": "fine"}:
		_errors.append("Updating the quality tier must not re-import the book.")
	edit.chapter_target.value = 2560
	if not edit.build_payload().get("create_copy", false) or edit._submit_btn.text != "新建作品":
		_errors.append("Re-splitting generated work needs a visible separate project action.")
	edit.chapter_target.value = 2531
	if edit.build_payload().has("create_copy") or edit._submit_btn.text != "保存设置":
		_errors.append("Restoring the chapter size should cancel the copy action.")
	edit.free()


func _check_chapter_redo(page) -> void:
	var requests := []
	var trials := []
	page.trial_requested.connect(func(indices): trials.append(indices))
	page.generate_requested.connect(func(indices, force): requests.append([indices, force]))
	page.set_chapters({"project_id": "probe", "project_chapter_count": 1, "chapters": [
		{"index": 0, "title": "第一章", "state": "none"},
		{"index": 1, "id": "selected", "title": "第二章", "state": "done", "in_project": true},
		{"index": 2, "title": "第三章", "state": "warn"},
	]})
	page.trial_btn.pressed.emit()
	if trials != [[0]] or not requests.is_empty() or page.trial_btn.text != "快速试玩":
		_errors.append("A trial must preserve the selection and leave the full project alone.")
	page.generate_btn.pressed.emit()
	if requests != [[[0], false]] or page.generate_btn.text != "完整生成":
		_errors.append("A fresh selection should start immediately without a forced rebuild.")
	requests.clear()
	page._checks[1].toggled.emit(true)
	if not page.art_btn.disabled or not page.selected_art_chapters().is_empty():
		_errors.append("Mixed unbuilt and completed chapters cannot silently open a partial art quote.")
	for action in [0, 1, 2]:
		page.generate_btn.pressed.emit()
		await _settle()
		var dialog: UIModal = page.modal_layer.get_child(-1)
		if dialog.title_text != "重新生成已有章节？" or dialog.footer.get_child_count() != 3:
			_errors.append("A mixed selection needs a choice to keep existing chapters.")
			return
		var button: UIButton = dialog.footer.get_child(action)
		_check_button(dialog, button)
		_click(button)
		await _settle()
		if action == 0 and (not requests.is_empty() or page._picked_indices() != [0, 1]):
			_errors.append("Cancel must keep the selection and submit nothing.")
	page.clear_selection()
	page._checks[1].toggled.emit(true)
	await _settle()
	await _check_reachable(page.art_btn, "Selected chapter art")
	if page.art_btn.disabled or page.selected_art_chapters() != ["selected"]:
		_errors.append("Selected chapter art must preserve the package chapter id.")
	page.set_busy(true)
	if not page.art_btn.disabled:
		_errors.append("Art estimates must wait for the active job.")
	page.set_busy(false)
	page.clear_selection()
	page._checks[2].toggled.emit(true)
	page.generate_btn.pressed.emit()
	await _settle()
	var redo: UIModal = page.modal_layer.get_child(-1)
	_click(redo.footer.get_child(-1))
	await _settle()
	if requests != [[[0], false], [[0, 1], true], [[2], true]]:
		_errors.append("Chapter redo submitted the wrong selection or force flag: %s" % str(requests))


func _check_compact_workshop(spec: Dictionary) -> void:
	root.size = Vector2i(800, 650)
	UITheme.interface_font_scale = 1.35
	UITheme.apply(spec, 2.0, true)
	var studio := StudioView.new()
	studio.theme = ThemeRegistry.build_godot_theme(spec)
	root.add_child(studio)
	await _settle()

	var next_button: UIButton = studio.overview_page.next_btn
	await _check_reachable(next_button, "Workshop overview action")
	_click(next_button)
	await _settle()
	if not studio.import_dialog.visible:
		_errors.append("The overview action did not open the import dialog.")
	var wizard: StudioImportDialog = studio.import_dialog
	if wizard.footer.get_child_count() != 3 or wizard._submit_btn.text != "导入" or wizard.build_payload().has("ui_theme"):
		_errors.append("Import must only offer cancel and import, without selecting a theme.")
	if "*.epub" not in wizard.file_dialog.filters[0] or "*.docx" not in wizard.file_dialog.filters[0]:
		_errors.append("Document filters missing from import.")
	wizard._on_submit_pressed()
	await _settle()
	if not wizard.error_label.is_visible_in_tree():
		_errors.append("The import error must remain visible above the footer.")
	wizard.set_error("")
	studio.import_dialog._set_mode(1)
	await _settle()
	await _check_reachable(studio.import_dialog.title_edit, "Import title field")
	wizard.chapter_mode_opt.select(3)
	wizard.chapter_mode_opt.item_selected.emit(3)
	await _settle()
	await _check_reachable(wizard.chapter_target, "Import target chapter size")
	if wizard.build_payload().get("chapter_target_chars") != 4000:
		_errors.append("Character target missing from chapter import.")
	var preview := {"_status": 200, "total_chapters": 1, "total_chars": 642, "first_chars": 642}
	wizard.show_preview(preview, wizard._preview_revision)
	if "包含全文" not in wizard._preview_label.text:
		_errors.append("Import preview must identify the entire manuscript.")
	var previous := wizard._preview_revision
	wizard.chapter_target.value = 500
	wizard.show_preview(preview, previous)
	if not wizard._preview_label.text.is_empty():
		_errors.append("Stale import preview survived a change in chapter size.")
	await _check_reachable(wizard._advanced_btn, "Advanced import options")
	var before := wizard.mode_tabs.size
	_click(wizard._advanced_btn)
	await _settle()
	if not wizard._advanced_box.visible or wizard.mode_tabs.size != before:
		_errors.append("Expanding advanced settings resized the manuscript editor.")
	await _check_reachable(wizard.lib_dir_edit, "Advanced library field")
	wizard._toggle_advanced()
	await _settle()
	if wizard._advanced_box.visible or wizard._advanced_btn.button_pressed:
		_errors.append("Advanced import controls did not collapse.")
	studio.import_dialog.close()
	await _settle()

	var overview: Control = studio.overview_page
	var group := {"id": "review", "group": true, "count": 260, "members": [{"id": "one"}]}
	overview.set_inbox({"count": 300, "items": [group]})
	var header: Control = overview.inbox_box.get_child(-1).get_child(0)
	if overview.inbox_count_chip.text != "300" or "260" not in header.get_child(2).text:
		_errors.append("The overview must show the full inbox and group counts.")
	header.get_child(0).pressed.emit()
	if overview.inbox_count_chip.text != "300" or overview.inbox_box.get_child(-1).get_child_count() != 2:
		_errors.append("Expanding a partial group must preserve the inbox total.")
	overview.set_inbox({"items": [group]})
	if overview.inbox_count_chip.text != "260":
		_errors.append("Older inbox responses must still count all group members.")
	overview.set_inbox({})
	overview.set_progress_links({}, true)
	await _settle()
	await _check_reachable(overview.quick_start, "Quick generation")
	await _check_reachable(overview.project_settings, "Project settings from overview")
	var plan := {
		"art_plan": _art_quote(),
		"total_chapters": 1, "total_chars": 1000, "starter_title": "未分章",
		"chapter_indices": [0], "text": {"amount": 0.25, "units": 2000}, "model": "test",
		"brief_chars": 1000,
		"masters": {"characters": ["a", "b"], "backend": "comfyui", "needs_framing": false,
			"estimate": {"amount": 1.5, "unit_price": 0.75}},
	}
	plan.art_plan.targets = {"background":{"room":"房间"}, "cg":{"cg.a":"相遇", "cg.b":"告别"}, "item":{"item.a":"怀表"}}
	var quick := preload("res://scripts/workshop/quick_start.gd").new(plan, false, false)
	if "全文" not in quick.chapters.text or "1 章" not in quick.chapters.text:
		_errors.append("A single detected chapter must be identified as the entire manuscript.")
	root.add_child(quick)
	quick.open()
	await _settle()
	await _check_reachable(quick.portraits, "Quick portrait option")
	await _check_reachable(quick.submit, "Quick generation confirmation")
	quick.portraits.button_pressed = true
	if "0.2500" not in quick.total.text or "再确认" not in quick.total.text:
		_errors.append("Quick generation should quote images again after chapters.")
	quick.chapters.button_pressed = false
	if quick.submit.disabled or "1.5000" not in quick.total.text:
		_errors.append("Quick generation should quote missing portraits independently.")
	quick.portraits.button_pressed = false
	quick.backgrounds.button_pressed = true
	quick.illustrations.button_pressed = true
	quick._cg_choices["cg.b"].button_pressed = false
	if quick.media_batches() != [["room"], ["cg.a"]] or "1.5000" not in quick.total.text:
		_errors.append("Quick generation must quote just the selected artwork.")
	quick._cg_choices["item.a"].button_pressed = true
	if quick.media_batches() != [["room"], ["cg.a"], ["item.a"]] or "2.2500" not in quick.total.text or "信物 1" not in quick._portrait_action:
		_errors.append("Item illustrations should be opt-in and priced one at a time.")
	quick.backgrounds.button_pressed = false
	quick.illustrations.button_pressed = false
	quick.portraits.button_pressed = true
	plan.masters.outfits = ["a/suit/neutral"]
	plan.masters.expressions = {"key": ["a/suit/happy"], "dependent": ["a/suit/happy"]}
	quick._tier.select(1)
	quick._update()
	if quick.selected_plan().selection.count != 4 or "3.0000" not in quick.total.text:
		_errors.append("Outfit and missing key expression should both be quoted.")
	quick._looks.button_pressed = false
	if quick.selected_plan().selection.count != 2:
		_errors.append("Excluded outfit should exclude its dependent facial edits.")
	_click(quick.submit)
	await _settle()
	var prompt: UIModal = quick.get_child(-1)
	_check_button(prompt, prompt.footer.get_child(0))
	_click(prompt.footer.get_child(0))
	await _settle()
	if not quick.visible or not quick.portraits.button_pressed:
		_errors.append("Cancelling generation must preserve the selection.")
	quick.free()

	var scoped: Dictionary = plan.duplicate(true)
	scoped.chapter_indices = []
	scoped.masters.chapter_ids = ["chosen"]
	quick = preload("res://scripts/workshop/quick_start.gd").new(scoped, false, false)
	root.add_child(quick)
	quick.open()
	await _settle()
	await _check_reachable(quick.submit, "Confirm art for completed chapters")
	if quick.total.get_parent() == quick.body or not quick.total.get_global_rect().intersects(quick.card.get_global_rect()):
		_errors.append("The current subtotal should remain next to the submit button while scrolling.")
	quick._looks.button_pressed = false
	quick.backgrounds.button_pressed = true
	if "3 张" not in quick.total.text or "2.2500" not in quick.total.text:
		_errors.append("The selected art subtotal must include only the current selections.")
	if quick.chapters.visible or quick.chapters.button_pressed or not quick.chapters.disabled or quick.selected_plan().chapter_ids != ["chosen"]:
		_errors.append("A scoped art plan must never include a text rebuild or lose the selected IDs.")
	scoped.masters.estimate.unit_price = null
	quick._update()
	if "费用未知" not in quick.total.text or "¥" in quick.total.text:
		_errors.append("An unpriced batch must show unknown cost.")
	scoped.masters.estimate.unit_price = 0.0
	quick._update()
	if "¥0.0000" not in quick.total.text:
		_errors.append("An explicit zero rate must remain distinct from an unknown rate.")
	quick.free()
	plan.redo_chapters = {"chapter_indices": [0], "text": plan.text}
	plan.chapter_indices = []
	plan.masters = {"redo": plan.masters, "characters": []}
	quick = preload("res://scripts/workshop/quick_start.gd").new(plan, false, false)
	root.add_child(quick)
	var requests := []
	quick.confirmed.connect(func(story: bool, art: bool) -> void: requests.append([story, art]))
	quick.open()
	await _settle()
	if not quick.submit.disabled or quick._breakdown.visible:
		_errors.append("Completed options must start unchecked with no redo quote.")
	for box: CheckBox in [quick.chapters, quick.portraits]:
		await _check_reachable(box, "Quick generation completed option")
		if box.disabled or "已完成" not in box.text:
			_errors.append("Completed options must be labelled and selectable.")
		_click(box)
		await _settle()
		prompt = quick.get_child(-1)
		_click(prompt.footer.get_child(0))
		await _settle()
		if box.button_pressed:
			_errors.append("Cancelling a redo should leave the completed option unchecked.")
		_click(box)
		await _settle()
		prompt = quick.get_child(-1)
		_click(prompt.footer.get_child(1))
		await _settle()
		if not box.button_pressed:
			_errors.append("Accepting a redo should select the completed option.")
	await _check_reachable(quick.submit, "Quick generation redo")
	_click(quick.submit)
	await _settle()
	prompt = quick.get_child(-1)
	if not requests.is_empty() or "0.2500" not in prompt.body.get_child(0).text:
		_errors.append("Submission must wait for the final cost confirmation.")
	_click(prompt.footer.get_child(1))
	await _settle()
	if requests != [[true, true]] or quick.visible:
		_errors.append("Final confirmation should submit exactly once.")
	quick.queue_free()
	overview.set_story_brief(null)
	overview.set_plan([["题材", "未选择"]])
	await _settle()
	await _check_reachable(overview._brief_draft, "Story brief draft")
	overview.set_busy(true)
	if not overview.project_settings.disabled:
		_errors.append("Project settings must wait for the active generation job.")
	overview.set_busy(false)
	overview.show_story_brief_draft("初稿")
	overview.show_story_brief_draft("迟到的结果")
	if overview._brief_edit.text != "初稿" or overview._brief_save.disabled or not overview._brief_draft.disabled:
		_errors.append("A draft must stay editable until saved and never replace existing text.")
	studio.step_tabs.current_tab = studio.char_panel.get_index()
	studio.char_panel.set_project("layout_probe")
	studio.char_panel.set_entities_data({})
	await _settle()
	for button in studio.char_panel.find_children("*", "Button", true, false):
		if button.text == "识别人物与地点":
			_errors.append("The character page must not offer standalone extraction.")
	var cast: StudioCharacterPanel = studio.char_panel
	await _check_reachable(cast._sort_picker, "Character sorting")
	cast.set_entities_data({
		"effective": {"characters": [
			{"id": "d", "display_name": "角色10"}, {"id": "a", "display_name": "角色1"},
			{"id": "b", "display_name": "角色2"}, {"id": "c", "display_name": "角色3"},
		], "locations": [
			{"id": "d", "display_name": "地点10", "mention_count": 4},
			{"id": "a", "display_name": "地点1", "mention_count": 4},
			{"id": "b", "display_name": "地点2"},
			{"id": "c", "display_name": "地点3", "mention_count": 12},
		]},
		"mention_counts": {"b": 12, "c": 4, "d": 4},
	})
	cast.name_edit.text = "未保存"
	var orders := ["bcda", "acdb", "abcd", "dcba"]
	for i in range(orders.size()):
		if i > 0:
			cast._sort_picker.select(i)
			cast._sort_picker.item_selected.emit(i)
		var ids := ""
		for character in cast._characters:
			ids += str(character.id)
		if ids != orders[i] or cast._selected_id != "b" or cast.name_edit.text != "未保存":
			_errors.append("Character sort %d changed selection, draft or order: %s" % [i, ids])
	cast._card_buttons[0].pressed.emit()
	if cast.name_edit.text != "角色10":
		_errors.append("Sorted card opened the wrong character.")
	cast._seg.select(1, true)
	await _settle()
	await _check_reachable(cast._location_sort_picker, "Location sorting")
	var location_orders := ["cadb", "badc", "abcd", "dcba"]
	for i in range(location_orders.size()):
		if i > 0:
			cast._location_sort_picker.select(i)
			cast._location_sort_picker.item_selected.emit(i)
		var ids := ""
		for location in cast._locations:
			ids += str(location.id)
		if ids != location_orders[i] or cast._sort_picker.selected != 3:
			_errors.append("Location sort %d changed character sorting or location order: %s" % [i, ids])
	cast._seg.select(0, true)

	studio.activity.show_summary({"pending_speakers": 150}, true)
	studio.step_tabs.current_tab = studio.assets_page.get_index()
	await _settle()
	await _check_reachable(studio.assets_page.art_plan, "Art plan from assets")
	for button in studio.assets_page.nav_row.get_children():
		if button is Button and button.text == "一键生成":
			_errors.append("Quick start belongs on the overview only.")
	if studio.activity._review.visible or "待确认" in studio.activity._usage.text or not studio.activity._play.visible:
		_errors.append("Assets page must hide recognition warnings but keep play available.")
	studio.step_tabs.current_tab = studio.chapters_page.get_index()
	if not studio.activity._review.visible:
		_errors.append("Leaving assets did not restore the review action.")
	studio.activity.clear_generation()
	await _settle()
	await _check_reachable(studio.chapters_page.generate_btn, "Chapter generation action")
	await _check_reachable(studio.chapters_page.trial_btn, "Isolated chapter trial")
	await _check_chapter_redo(studio.chapters_page)
	for button in studio.chapters_page.find_children("*", "BaseButton", true, false):
		if button.text in ["识别人物与地点", "自动编排探索"]:
			_errors.append("Secondary generation controls must stay off the chapters page.")
	studio._set_text_model_state({"locality": "local", "base_url": "http://localhost"})
	if studio._offline_text or "粗估" not in studio.chapters_page.price_lbl.text:
		_errors.append("Local text models must work without a key and show the configured estimate.")
	studio._set_text_model_state({"demo_mode": true, "api_key_configured": true})
	studio.chapters_page.set_estimate({"estimate":{"amount":11.8}})
	if not studio._offline_text or "费用 ¥0" not in studio.chapters_page.price_lbl.text or "粗估" in studio.chapters_page.price_lbl.text:
		_errors.append("Demo mode must show zero text cost, even after a stale online estimate arrives.")
	studio._set_text_model_state({"locality": "remote", "allow_remote": false})
	if not studio._offline_text:
		_errors.append("Chapter generation without a model must use local rules.")
	var remote_model := {"base_url":"https://example.invalid", "api_key_configured":true, "allow_remote":false}
	studio._set_text_model_state(remote_model)
	if not studio._offline_text or studio.model_configured or not studio._text_setup.visible or "未授权" not in studio._text_setup.text:
		_errors.append("Credentials alone must not imply permission to analyze a novel.")
	remote_model.allow_remote = true
	studio._set_text_model_state(remote_model)
	if studio._offline_text or not studio.model_configured or studio._text_setup.visible:
		_errors.append("Authorizing a remote model should clear the offline reminder.")
	studio.step_tabs.current_tab = studio.storyboard_panel.get_index()
	studio.storyboard_panel.set_scenes_overview({"chapters": [{"id": "chapter-1", "index": 0, "title": "第一章"}]}, false)
	await _settle()
	var chapter_requests: Array[bool] = []
	studio.storyboard_panel.select_chapters_requested.connect(func() -> void: chapter_requests.append(true))
	var select_chapters: UIButton = studio.storyboard_panel.select_chapters_btn
	await _check_reachable(select_chapters, "Storyboard chapter selection")
	_click(select_chapters)
	if chapter_requests.size() != 1:
		_errors.append("The wrapped storyboard button did not receive the click.")
	studio.step_tabs.current_tab = studio.storyboard_panel.get_index()
	await _settle()
	await _check_review_navigation(studio.storyboard_panel)
	await _check_direction_controls(studio.storyboard_panel)
	root.size = Vector2i(1920, 1080)
	UITheme.interface_font_scale = 1.0
	UITheme.apply(spec, 1.0, true)
	await _settle()
	await _check_direction_controls(studio.storyboard_panel)
	root.size = Vector2i(800, 650)
	UITheme.interface_font_scale = 1.35
	UITheme.apply(spec, 2.0, true)
	await _settle()

	var settings: StudioConnectionCenter = studio.settings_dialog
	settings.open()
	await _settle()
	await _check_reachable(settings._section_picker, "Settings section picker")
	await _check_reachable(settings.allow_remote_chk, "Text model privacy control")
	if settings.collect_patch().allow_remote or settings.collect_patch().has("window_resolution"):
		_errors.append("Initial settings should not authorize analysis or resize the window.")
	settings.allow_remote_chk.button_pressed = true
	if not settings.collect_patch().allow_remote or settings.collect_patch().has("window_resolution"):
		_errors.append("Changing privacy must leave the current window alone.")
	settings.scale_opt.get_popup().index_pressed.emit(3)
	if settings.collect_patch().get("ui_scale") != 1.15 or settings.collect_patch().has("window_resolution"):
		_errors.append("UI scaling must not restore a preset window size.")
	settings.resolution_opt.get_popup().index_pressed.emit(0)
	if settings.collect_patch().get("window_resolution") != "maximized":
		_errors.append("Selecting a display mode should send it on save.")
	settings.select_section("global")
	await _settle()
	if not settings.allow_remote_chk.is_visible_in_tree() or not settings.allow_remote_chk.button_pressed:
		_errors.append("Global privacy must share the text model switch.")
	settings.select_section("text")
	await _settle()
	var key_edit: LineEdit = settings.api_key_edit
	await _check_reachable(key_edit, "Settings API key field")
	_click(key_edit)
	var key := InputEventKey.new()
	key.keycode = KEY_A
	key.unicode = "a".unicode_at(0)
	key.pressed = true
	root.push_input(key, true)
	if key_edit.text != "a":
		_errors.append("The compact settings field did not accept keyboard input after clicking.")
	settings.price_edits.text.text = "3.75"
	settings.price_edits.price_per_mtok_in.text = "0"
	settings.price_edits.price_per_mtok_out.text = "6.25"
	settings.set_available_models({"ok":true, "models":[{"id":"gateway-only", "ref_price":99}]})
	if settings._model_picker.selected != -1 or settings._model_picker.item_count != 1 or settings._manual_model.visible:
		_errors.append("Model discovery must not preselect an arbitrary model or show manual input.")
	settings._model_picker.get_popup().index_pressed.emit(0)
	if settings.collect_patch().model != "gateway-only":
		_errors.append("Model selection did not reach the saved patch.")
	var priced := settings.collect_patch()
	if priced.unit_prices.text != 3.75 or priced.price_per_mtok_in != 0.0 or priced.price_per_mtok_out != 6.25:
		_errors.append("Switching models changed the author's rates or lost a free tier.")
	settings.price_edits.price_per_mtok_in.text = ""
	if settings.collect_patch().price_per_mtok_in != null:
		_errors.append("A missing input price must remain unknown.")
	settings.budget_edit.text = "-1"
	if settings._check_prices():
		_errors.append("An invalid budget must not silently clear the cap.")
	settings.budget_edit.text = "1.5"
	if not settings._check_prices():
		_errors.append("Valid rates and a positive budget must be accepted.")
	settings.select_section("text")
	key_edit.text_changed.emit("new-key")
	if not settings._model_picker.disabled or settings.collect_patch().model != "":
		_errors.append("Changing credentials must invalidate the previous model list and selection.")
	settings.set_available_models({"ok":false, "error":"unavailable"})
	settings._text_model_row.get_child(-1).pressed.emit()
	settings.model_edit.text = "custom"
	if not settings._manual_model.visible or settings.collect_patch().model != "custom":
		_errors.append("Manual fallback failed.")
	settings.set_catalog({"image_unit_price":0.375, "selected":{"image":"image_cloud"}, "capabilities":{"image":[{
		"id":"image_cloud", "locality":"remote",
		"fields":[{"name":"base_url"}, {"name":"api_key", "type":"secret"}, {"name":"model"}]
	}, {"id":"none", "locality":"none", "testable":false},
	{"id":"debug_placeholder", "locality":"local", "testable":false},
	{"id":"comfyui", "locality":"local", "testable":true}],
	"voice":[{"id":"none", "locality":"none", "testable":false}, {"id":"tts_openai", "locality":"remote"}]}})
	settings.select_section("image")
	await _settle()
	var description: TextEdit = settings._sandbox_split.find_children("*", "TextEdit", true, false)[0]
	if description.size.y < UITheme.px(150) or not settings._image_concurrency.is_visible_in_tree():
		_errors.append("Image API controls must have concurrency and a multiline portrait description.")
	if "0.3750" not in settings._sandbox_run_btn.text:
		_errors.append("Sandbox must quote the stored rate before submitting.")
	var unpriced: Dictionary = settings._catalog.duplicate(true)
	unpriced.image_unit_price = null
	settings.set_catalog(unpriced)
	settings.show_budget_status({"month_spent": 0.0, "month_unpriced_images": 2})
	if "费用未知" not in settings._sandbox_run_btn.text or "2 张图片费用未知" not in settings._budget_label.text:
		_errors.append("Unknown image prices must be visible in both the sandbox and the budget.")
	var remote: UIButton = settings._remote_buttons["image/image_cloud"]
	var address: LineEdit = settings._backend_edits.image.base_url
	address.text = "https://approved.invalid"
	settings.remote_result("image", "image_cloud", {"_status": 200, "remote_confirmed": {"image/image_cloud": true}, "backend_config": {"image/image_cloud": {"base_url": address.text}}})
	if "撤销授权" not in remote.text:
		_errors.append("Authorized endpoint should be revocable.")
	address.text = "https://another.invalid"
	address.text_changed.emit(address.text)
	if "撤销授权" in remote.text:
		_errors.append("Changing the endpoint must invalidate the prior approval.")
	if settings.collect_patch().image_concurrency != 4:
		_errors.append("Image concurrency should default to four.")
	settings._image_concurrency.select(1)
	if settings.collect_patch().image_concurrency != 2:
		_errors.append("Image concurrency did not reach the saved patch.")
	var image_edit: LineEdit = settings._backend_edits.image.model
	if not settings._image_model_picker.disabled or image_edit.is_visible_in_tree():
		_errors.append("Image discovery should start empty with manual input hidden.")
	settings.set_available_image_models({"ok":true, "models":[{"id":"paint"}]})
	if settings._image_model_picker.selected != -1:
		_errors.append("Image discovery preselected a model.")
	settings._image_model_picker.get_popup().index_pressed.emit(0)
	if settings.collect_patch().backend_config["image/image_cloud"].model != "paint":
		_errors.append("Image model selection did not reach the saved patch.")
	var old_request := settings.image_request_id
	settings._backend_edits.image.api_key.text_changed.emit("new-key")
	if settings.image_request_id == old_request or not settings._image_model_picker.disabled or image_edit.text != "":
		_errors.append("Changed credentials did not invalidate image discovery.")
	settings.set_available_image_models({"ok":false, "error":"unavailable", "models":[{"id":"stale"}]})
	settings._image_model_row.get_child(-1).pressed.emit()
	image_edit.text = "custom-image"
	if not settings._image_model_picker.disabled or not image_edit.is_visible_in_tree() or settings._collect_backend_values("image").model != "custom-image":
		_errors.append("Image manual fallback failed.")
	for step in [["image", 1, false], ["image", 2, false], ["image", 3, true], ["voice", 0, false], ["voice", 1, true]]:
		var cap: String = step[0]
		settings.select_section(cap)
		var picker: OptionButton = settings._backend_pickers[cap]
		picker.select(step[1])
		picker.item_selected.emit(step[1])
		await _settle()
		if settings._test_labels[cap].get_parent().get_child(0).is_visible_in_tree() != step[2]:
			_errors.append("Connection test visibility disagrees with the selected backend: " + str(step))
		if cap == "image" and (settings._image_concurrency.is_visible_in_tree() != step[2] or settings.collect_patch().image_concurrency != 2):
			_errors.append("Switching backends should hide concurrency without resetting it.")
	studio.free()

	var gallery := SaveGalleryModal.new()
	gallery.theme = ThemeRegistry.build_godot_theme(spec)
	root.add_child(gallery)
	gallery.open_gallery("layout-probe-empty", "save")
	await _settle()
	var slot := gallery._grid.get_child(-1).get_child(-1) as Button
	var saved: Array[String] = []
	gallery.slot_save_requested.connect(saved.append)
	await _check_reachable(slot, "Last save slot")
	_click(slot)
	if saved.size() != 1:
		_errors.append("The last save slot was unreachable in the compact gallery.")
	gallery.free()


func _check_export() -> void:
	var dialog := preload("res://scripts/workshop/export_dialog.gd").new(
		"风雪断剑录".repeat(16), true, OS.get_user_data_dir()
	)
	root.add_child(dialog)
	dialog.open()
	await _settle()
	_check_button(dialog, dialog._submit)
	_check_button(dialog, dialog._cancel)
	if dialog._body_scroll.get_h_scroll_bar().visible or dialog._targets() != ["windows", "web"]:
		_errors.append("Export dialog overflowed or did not default to both players.")
	for key in ["windows", "web"]:
		dialog._body_scroll.ensure_control_visible(dialog._options[key])
		await _settle()
		_click(dialog._options[key])
	if not dialog._submit.disabled:
		_errors.append("Empty export still enabled.")
	dialog._options.storypack.button_pressed = true
	var requests: Array = []
	dialog.submitted.connect(func(targets: Array[String], _path: String, rights: String) -> void: requests.append([targets, rights]))
	dialog._purpose.select(1)
	dialog._purpose.item_selected.emit(1)
	if not dialog._submit.disabled or not dialog._confirm.visible:
		_errors.append("Public export did not require confirmation.")
	dialog._confirm.button_pressed = true
	dialog._purpose.select(2)
	dialog._purpose.item_selected.emit(2)
	if not dialog._submit.disabled:
		_errors.append("Public export retained confirmation after changing rights.")
	dialog._confirm.button_pressed = true
	_click(dialog._submit)
	if requests != [[["storypack"], "authorized"]] or not dialog._submit.disabled:
		_errors.append("Export submitted incorrect targets or allowed a duplicate click.")
	dialog.finish({"_status": 200, "export_dir": OS.get_user_data_dir(), "storypack_path": "game.storypack"})
	await _settle()
	_check_button(dialog, dialog._submit)
	dialog.free()


func _art_quote() -> Dictionary:
	return {
		"chapter_count": 1, "total": 9, "missing": 6, "default_price": false, "full_amount": 6.75,
		"estimate": {"unit_price": 0.75, "amount": 4.50},
		"names": {"portrait": ["云禾"], "item": ["旧录音带"]}, "extras": ["引导员"], "chapters": ["试音"],
		"expressions": {"names": [{"name":"云禾","expression":"happy"}], "key": {"units":1,"amount":0.75}, "all": {"units":1,"amount":0.75}, "supported":true},
		"categories": {
			"portrait": {"total": 3, "missing": 2, "amount": 1.50},
			"outfit": {"total": 1, "missing": 0, "amount": 0},
			"background": {"total": 3, "missing": 2, "amount": 1.50},
			"cg": {"total": 1, "missing": 1, "amount": 0.75},
			"item": {"total": 1, "missing": 1, "amount": 0.75},
		},
	}


func _check_art_plan() -> void:
	var style := preload("res://scripts/workshop/art_style.gd").new({
		"active": {"visual_style": "暖橙细描"}, "suggested_visual_style": "低饱和水彩",
		"preset": [{"valid":true, "id":"paint", "name":"画布", "settings":{"visual_style":"明亮色块"}},
			{"valid":false, "id":"bad", "name":"坏包", "settings":{"visual_style":"不可选"}}],
	})
	root.add_child(style)
	var changes := []
	style.save_requested.connect(changes.append)
	style.open()
	await _settle()
	if style.picker.item_count != 4 or style.editor.text != "暖橙细描" or not style.submit.disabled:
		_errors.append("Style settings must preserve custom input and hide invalid presets.")
	style.picker.item_selected.emit(1)
	if style.editor.text != "低饱和水彩":
		_errors.append("Work recommendation is not selectable.")
	style.picker.item_selected.emit(2)
	_click(style.submit)
	if changes != [{"visual_style":"明亮色块"}]:
		_errors.append("Art should not apply the preset's nonvisual preferences.")
	style.picker.item_selected.emit(0)
	style.reference._options.select(1)
	style.reference._options.item_selected.emit(1)
	_click(style.submit)
	if changes.size() != 2 or changes.back().get("style_reference") != {"kind":"none"}:
		_errors.append("Clearing a project image must not require changing the saved text.")
	style.free()
	var receipt := preload("res://scripts/workshop/art_plan.gd").receipt_text([
		{"reported_units": 2, "reported_cny": 0.65},
		{"estimated_units": 1, "estimated_cny": 0.50, "cached_units": 3, "saved_cny": 1.50}
	])
	for term in ["合计约 ¥1.15", "回执 2 张 ¥0.65", "估算 1 张 ¥0.50", "缓存 3 张", "预计省 ¥1.50"]:
		if term not in receipt:
			_errors.append("Mixed receipt missing: " + term)
	receipt = preload("res://scripts/workshop/art_plan.gd").receipt_text([
		{"unpriced_units": 2, "cached_units": 1, "saved_cny": null}
	])
	if "2 张费用未知" not in receipt or "¥" in receipt:
		_errors.append("A missing rate cannot imply free images or savings.")
	var dialog := preload("res://scripts/workshop/art_plan.gd").new(_art_quote())
	root.add_child(dialog)
	var events := []
	dialog.price_requested.connect(func() -> void: events.append("budget"))
	dialog.open()
	await _settle()
	var labels := []
	for label in dialog.body.find_children("*", "Label", true, false):
		labels.append(label.text)
		if label.is_visible_in_tree() and not dialog._body_scroll.get_global_rect().grow(1).encloses(label.get_global_rect()):
			_errors.append("Art plan row clipped: " + label.text)
	for value in ["定妆照", "剧情换装", "场景背景", "剧情 CG", "信物插图", "预计补齐费用 ¥4.50", "预计省 ¥2.25", "云禾 · 开心", "免定妆路人  ·  引导员"]:
		if value not in "\n".join(labels):
			_errors.append("Art plan missing: " + value)
	_check_button(dialog, dialog.footer.get_child(0))
	_click(dialog.footer.get_child(0))
	await _settle()
	if events != ["budget"] or dialog.visible:
		_errors.append("The art budget shortcut must close the plan and open settings.")
	dialog.free()


func _check_outfits() -> void:
	var dialog := preload("res://scripts/workshop/outfit_dialog.gd").new("suit", "p2")
	root.add_child(dialog)
	var changes := []
	dialog.submitted.connect(changes.append)
	dialog.open()
	dialog.populate({"name": "林青", "variants": [
		{"id": "default", "label": "常服", "scene_count": 1, "full_grid": [], "prompt": ""},
		{"id": "suit", "label": "西装", "scene_count": 1, "full_grid": [], "prompt": ""},
	], "scenes": [
		{"anchor": "p1", "index": 1, "title": "入学", "variant": "default", "manual": false},
		{"anchor": "p2", "index": 2, "title": "见面", "variant": "suit", "manual": false},
	]})
	await _settle()
	_check_button(dialog, dialog._apply)
	if dialog._scene.get_selected_metadata() != "p2":
		_errors.append("The scene selected from stage was lost.")
	var first := dialog._cards.get_child(0) as Button
	var preview := first.get_child(0).get_child(0) as TextureRect
	var title := dialog._cards.get_child(1).get_child(0).get_child(1) as Label
	if preview.size.y < UITheme.px(40) or not first.get_global_rect().encloses(preview.get_global_rect()):
		_errors.append("Outfit card must contain a visible portrait.")
	_click(preview)
	await _settle()
	if dialog.selected != "default":
		_errors.append("Clicking the thumbnail must select its outfit.")
	_click(title)
	await _settle()
	if dialog.selected != "suit":
		_errors.append("The outfit title must be inside the same clickable card.")
	_click(dialog._actions.get_child(0))
	await _settle()
	await _check_reachable(dialog._actions.get_child(1), "Create outfit")
	_click(dialog._actions.get_child(2))
	await _settle()
	_click(first)
	await _settle()
	dialog._scope.select(2)
	dialog._scope.item_selected.emit(2)
	dialog._checks.get_child(0).button_pressed = true
	await _settle()
	_click(dialog._apply)
	if changes != [{"op": "assign", "variant": "default", "anchors": ["p1", "p2"], "follow": false}]:
		_errors.append("Unexpected outfit selection: " + str(changes))
	dialog.queue_free()
	await _settle()


func _run() -> void:
	root.size = Vector2i(1280, 720)
	var spec: Dictionary = ThemeRegistry.default_theme_spec()
	UITheme.apply(spec, 1.25, true)
	await _check_outfits()
	await _check_art_plan()
	var home := HomeView.new()
	home.theme = ThemeRegistry.build_godot_theme(spec)
	root.add_child(home)
	home.project_delete_requested.connect(_delete_requests.append)
	home._open_delete_modal("layout_probe", "《风雪断剑录（全特性评估案例）》")
	await _settle()

	var modal: UIModal = home.delete_modal
	var confirm: UIButton = modal.footer.get_child(0)
	_check_button(modal, modal._close_btn)
	_check_button(modal, confirm)
	_click(confirm)
	await _settle()
	if _delete_requests != ["layout_probe"] or modal.visible:
		_errors.append("Confirm button did not close the modal and emit the selected project.")
	var demos: Array[String] = []
	home.project_play_requested.connect(demos.append)
	var button_y := -1.0
	for card: UIEmptyState in home._demo_cards.get_children():
		if button_y >= 0 and absf(card._action.global_position.y - button_y) > 1.0:
			_errors.append("Different cover proportions must not shift the showcase buttons.")
		button_y = card._action.global_position.y
		_click(card._action)
	if demos.size() != home._demo_cards.get_child_count():
		_errors.append("A showcase card is not reachable on the empty shelf.")
	var expected := demos.duplicate()
	demos.clear()
	home.set_projects([{"project_id": "test", "title": "风雪断剑录".repeat(16), "playable": true}])
	await _settle()
	for link in home._demo_links.get_children():
		if link is UIButton:
			_click(link)
	if demos != expected:
		_errors.append("The populated shelf must open the same examples in the same order.")
	var previews: Array[String] = []
	home.web_play_requested.connect(previews.append)
	_click(home.next_web_btn)
	if previews != ["test"] or not root.get_visible_rect().encloses(home.next_btn.get_global_rect()):
		_errors.append("Home preview or workshop actions are not reachable.")
	home.free()
	await _check_import_transition()
	await _check_export()

	await _check_background_form(Vector2i(1280, 900))
	await _check_background_form(Vector2i(800, 650))
	root.size = Vector2i(1280, 780)
	await _check_apply_portraits(spec)
	await _check_portrait_search(spec)
	await _check_exploration_map_form(spec)
	root.size = Vector2i(1280, 720)
	var background := BackgroundInspector.new("layout_probe", "断桥客栈")
	if background._style != null or background.footer.get_child_count() != 3:
		_errors.append("Project style controls should be absent from the background editor.")
	root.add_child(background)
	background.open()
	await _settle()
	root.size = Vector2i(800, 600)
	UITheme.interface_font_scale = 1.35
	UITheme.apply(spec, 2.0, true)
	await _settle()
	_check_button(background, background._close_btn)
	var holder: ScrollContainer = background.card.get_child(0)
	for button in background.footer.get_children():
		holder.ensure_control_visible(button)
		await _settle()
		_check_button(background, button)
	if background.footer.get_line_count() <= 1:
		_errors.append("The background actions did not wrap when the window narrowed.")
	background.free()

	var player := InteractivePlayer.new()
	root.add_child(player)
	player.settings_modal._to_title_btn.show()
	player.settings_modal.open()
	await _settle()
	_click(player.settings_modal._to_title_btn)
	await _settle()
	if not player.confirm_modal.visible:
		_errors.append("The return button did not open the confirmation above stage settings.")
	else:
		_click(player.confirm_modal.footer.get_child(0))
		await _settle()
		if player.confirm_modal.visible or not player.settings_modal.visible:
			_errors.append("Cancel did not return to stage settings.")
	player.free()
	await _check_compact_workshop(spec)
	UITheme.shutdown()

	for error in _errors:
		printerr(error)
	if _errors.is_empty():
		print("MODAL_LAYOUT_OK")
	quit(0 if _errors.is_empty() else 1)
