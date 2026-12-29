extends SceneTree

var failures: Array[String] = []


func _initialize() -> void:
	_run.call_deferred()


func _readable(label: String, box: StyleBoxFlat, ink: Color, background: Color) -> void:
	var surface := background.blend(box.bg_color)
	var paper := surface.srgb_to_linear().get_luminance()
	var text := surface.blend(ink).srgb_to_linear().get_luminance()
	var contrast := (maxf(paper, text) + 0.05) / (minf(paper, text) + 0.05)
	if paper < 0.5 or contrast < 4.5:
		failures.append("%s: surface %s, text %s, contrast %.2f" % [label, surface, ink, contrast])


func _run() -> void:
	var host := PluginHost.new()
	root.add_child(host)
	host.scan_local_plugins("res://themes")  # Exclude locally installed community themes.
	if host.themes_by_id.has("pixel_retro"):
		failures.append("The retired theme is still listed by the player.")
	var dark: Dictionary = host.themes_by_id["default_ink_dark"]
	UITheme.apply(dark)
	var layer := CanvasLayer.new()
	root.add_child(layer)
	var list := ItemList.new()
	layer.add_child(list)
	var picker := OptionButton.new()
	picker.add_item("跟随主题")
	layer.add_child(UIField.new("字体", picker))
	var choices := UIChoicePanel.new()
	layer.add_child(choices)
	choices.set_options([
		{"text": "原著"}, {"text": "改编", "lineage": "derived"}, {"text": "未解锁", "allowed": false},
	])
	var dark_panel: Color = list.get_theme_stylebox("panel").bg_color

	UITheme.apply(host.themes_by_id["xuanzhi_light"])
	await process_frame
	var paper := UITheme.col("bg_panel")
	if list.get_theme_stylebox("panel").bg_color == dark_panel:
		failures.append("A mounted list kept its dark panel.")
	var dark_backdrop := UITheme.preview_backdrop("dark")
	if dark_backdrop.get_luminance() >= UITheme.preview_backdrop("light").get_luminance():
		failures.append("The portrait preview reversed the dark and light backdrops.")
	_readable("selected list item", list.get_theme_stylebox("selected_focus"),
		list.get_theme_color("font_selected_color"), paper)
	_readable("open picker", picker.get_theme_stylebox("pressed"),
		picker.get_theme_color("font_hover_pressed_color"), paper)
	var popup := picker.get_popup()
	_readable("popup selection", popup.get_theme_stylebox("hover"),
		popup.get_theme_color("font_hover_color"), paper)
	for button in choices.buttons():
		for state: String in ["normal", "hover", "pressed", "disabled"]:
			var key := "font_color" if state == "normal" else "font_" + state + "_color"
			_readable("choice " + state, button.get_theme_stylebox(state),
				button.get_theme_color(key), Color.BLACK)

	UITheme.apply(dark)
	await process_frame
	if list.get_theme_stylebox("panel").bg_color != dark_panel:
		failures.append("A mounted list kept its light palette after switching back.")
	layer.free()
	host.free()
	UITheme.shutdown()
	for failure in failures:
		printerr(failure)
	if failures.is_empty():
		print("LIGHT_THEME_OK")
	quit(0 if failures.is_empty() else 1)
