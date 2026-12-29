extends RefCounted
## Shared by the stage and exploration-map addon. Colors modulate the artwork only.

const CUE := "n2s.time_of_day"
const ART_TIME := "n2s.art_time_of_day"
const VARIANTS := "n2s.time_variants"
const PRESETS = preload("res://vocab/scene_lighting.json").data


static func label(period: String) -> String:
	return str(PRESETS["periods"].get(period, {}).get("label", ""))


static func cue(block: Dictionary) -> String:
	if block.get("condition"):
		return ""
	var period := str(block.get("extensions", {}).get(CUE, ""))
	return period if period != "unknown" and PRESETS["periods"].has(period) else ""


static func time_before(scene: Dictionary, blocks: Array, index: int) -> String:
	var period := str(scene.get("time_of_day", "unknown"))
	for i in range(clampi(index, 0, blocks.size())):
		if blocks[i] is Dictionary:
			var candidate := cue(blocks[i])
			if not candidate.is_empty():
				period = candidate
	return period


static func variant_asset(assets: Dictionary, base_asset: String, period: String, variants: Variant) -> String:
	var alternative: Variant = variants.get(period) if variants is Dictionary else null
	if alternative is String and assets.get(alternative, {}).get("kind") == "background":
		return alternative
	return base_asset


static func tint(scene: Dictionary, pkg: Dictionary, asset_id: String = "", exact: bool = false) -> Color:
	var period := str(scene.get("time_of_day", "unknown"))
	var asset: Dictionary = pkg.get("assets_by_id", {}).get(asset_id, {})
	var native: Variant = asset.get("extensions", {}).get(ART_TIME)
	if native == null and asset.get("resolver") == "placeholder":
		native = asset.get("request", {}).get("time_of_day")
	var result := Color.WHITE
	if not exact and native != period:
		var default_rgb: Variant = PRESETS["periods"].get(period, {}).get("rgb")
		var overrides: Variant = pkg.get("manifest", {}).get("extensions", {}).get("scene_lighting")
		var custom: Variant = overrides.get(period) if overrides is Dictionary else null
		result = _rgb(custom, _rgb(default_rgb))
	result *= _rgb(PRESETS["timeline"].get(str(scene.get("timeline", "present"))))
	result *= _rgb(PRESETS["weather"].get(str(scene.get("weather", "unknown"))))
	return result


static func _rgb(values: Variant, fallback: Color = Color.WHITE) -> Color:
	if not values is Array or values.size() != 3:
		return fallback
	for value in values:
		if not value is float and not value is int:
			return fallback
		if not is_finite(float(value)) or value < 0.0 or value > 1.0:
			return fallback
	return Color(values[0], values[1], values[2], 1.0)
