extends SceneTree

const StudioView = preload("res://scripts/studio/studio_view.gd")
const ThemeRegistry = preload("res://scripts/core/theme_registry.gd")

var _errors: Array[String] = []


func _initialize() -> void:
	_run.call_deferred()


func _run() -> void:
	UITheme.apply(ThemeRegistry.default_theme_spec(), 1.0, false)
	var studio := StudioView.new()
	root.add_child(studio)
	var opener := UIButton.new("查看大图")
	studio.add_child(opener)
	opener.grab_focus()

	var texture := ImageTexture.create_from_image(Image.create_empty(2, 2, false, Image.FORMAT_RGBA8))
	var viewer: UIModal = studio.portrait_case_viewer
	studio._open_inspector_portrait_image("立绘预览", texture, "")
	viewer.close()
	await viewer.closed
	if not opener.has_focus():
		_errors.append("Closing the portrait preview did not restore focus.")

	studio._open_inspector_portrait_image("立绘预览", texture, "")
	viewer.close()
	opener.queue_free()
	await viewer.closed
	if is_instance_valid(opener) or viewer.is_open():
		_errors.append("The preview did not finish closing after its opener was freed.")

	var inspector := Control.new()
	studio.add_child(inspector)
	inspector.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	var trigger := UIButton.new("删除候选")
	inspector.add_child(trigger)
	studio.assets_page.inspector_modal = inspector
	studio.assets_page._insp_delete_btn = trigger
	studio.assets_page._open_image_confirmation("删除候选", "", Callable())
	var confirm: UIModal = inspector.get_child(-1)
	confirm.close()
	trigger.queue_free()
	await confirm.closed
	await process_frame
	if is_instance_valid(trigger) or is_instance_valid(confirm):
		_errors.append("The delete confirmation did not clean up after its trigger was freed.")

	studio.free()
	UITheme.shutdown()
	for error in _errors:
		printerr(error)
	if _errors.is_empty():
		print("MODAL_FOCUS_OK")
	quit(0 if _errors.is_empty() else 1)
