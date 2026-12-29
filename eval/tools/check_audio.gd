extends SceneTree
## Decode the bundled catalog through the player's own audio loader.

const Loader = preload("res://scripts/package_loader.gd")


func _initialize() -> void:
	var libraries := ProjectSettings.globalize_path("res://").path_join("../../plugins/libraries").simplify_path()
	var errors := 0
	for library in ["n2s_story_music", "cc0_fx_foley"]:
		var folder := libraries.path_join(library)
		var catalog = JSON.parse_string(FileAccess.get_file_as_string(folder.path_join("library.json")))
		if not (catalog is Dictionary and catalog.get("assets") is Array and not catalog.assets.is_empty()):
			push_error("Empty or invalid catalog: " + library)
			errors += 1
			continue
		var loader := Loader.new()
		var decoded := 0
		for item in catalog.assets:
			var stream := loader.load_audio_rel({"root": folder}, item.file)
			if stream == null or not is_finite(stream.get_length()) or stream.get_length() <= 0.0:
				push_error("Unreadable audio: " + item.file)
				errors += 1
			else:
				decoded += 1
		loader.free()
		print("%s decoded %d/%d" % [library, decoded, catalog.assets.size()])
	quit(1 if errors else 0)
