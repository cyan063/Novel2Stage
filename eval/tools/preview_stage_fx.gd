extends SceneTree
## 直接打开工坊的内置特效预览，不读取或修改作品。

const FxLibrary = preload("res://scripts/workshop/fx_library.gd")


func _initialize() -> void:
	_open.call_deferred()


func _open() -> void:
	var spec := ThemeRegistry.default_theme_spec()
	UITheme.apply(spec)
	var library := FxLibrary.new()
	library.theme = ThemeRegistry.build_godot_theme(spec)
	root.title = library.title_text
	root.add_child(library)
	library.closed.connect(quit)
	library.open()


func _finalize() -> void:
	UITheme.shutdown()
