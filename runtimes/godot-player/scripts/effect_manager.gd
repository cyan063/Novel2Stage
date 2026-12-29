class_name EffectManager
extends Node
## 特效管理器、参数范围裁剪、光敏保护与降级链（含扩充粒子与冲击帧特效库）。

var active_persistent: Dictionary = {}
var reduce_effects: bool = false
const PACK_ID := "n2s_stage_fx"
const PACK_NAME := "通用舞台特效库"
const CATALOG = preload("res://vocab/effects.json").data.effects
var supported_effects := PackedStringArray(CATALOG.keys())


func capabilities() -> PackedStringArray:
	return supported_effects


func resolve_fallback(effect_name: String) -> String:
	var curr: String = effect_name
	while curr != "" and not supported_effects.has(curr):
		var fallback: Variant = CATALOG.get(curr, {}).get("fallback")
		curr = fallback if fallback is String else ""
	return curr


func clamp_params(effect_name: String, raw_params: Dictionary) -> Dictionary:
	var out: Dictionary = raw_params.duplicate(true)
	if out.has("intensity"):
		var val: float = clampf(float(out["intensity"]), 0.0, 1.0)
		if reduce_effects and effect_name in ["flash", "lightning", "impact_slash"]:
			val = minf(val, 0.25)
		elif reduce_effects and effect_name == "screen_shake":
			val = minf(val, 0.20)
		out["intensity"] = val
	if out.has("duration") and CATALOG.has(effect_name):
		var timing: Dictionary = CATALOG[effect_name].params.duration
		out["duration"] = clampf(float(out["duration"]), timing.min, timing.max)
	if out.has("zoom"):
		out["zoom"] = clampf(float(out["zoom"]), 1.0, 1.5)
	return out


func apply(intent: Dictionary) -> Dictionary:
	var requested: String = str(intent.get("effect", ""))
	var action: String = str(intent.get("action", "trigger"))
	var resolved: String = resolve_fallback(requested)
	if resolved == "":
		return {
			"status": "dropped",
			"requested": requested,
			"resolved": null,
			"reduce_effects": reduce_effects,
		}
	var raw_params: Dictionary = intent.get("params", {}) if typeof(intent.get("params")) == TYPE_DICTIONARY else {}
	var clamped: Dictionary = clamp_params(resolved, raw_params)
	if action == "start":
		active_persistent[resolved] = clamped
	elif action == "stop":
		active_persistent.erase(resolved)
	var status: String = "executed" if resolved == requested else "fallback"
	return {
		"status": status,
		"requested": requested,
		"resolved": resolved,
		"params": clamped,
		"reduce_effects": reduce_effects,
	}


func stop_all(except_names: PackedStringArray = PackedStringArray()) -> void:
	for k in active_persistent.keys():
		if not except_names.has(str(k)):
			active_persistent.erase(k)
