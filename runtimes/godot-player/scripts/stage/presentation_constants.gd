extends RefCounted


static func placement(previous: Dictionary, pos: String, point: Variant) -> Dictionary:
	if point is Dictionary and typeof(point.get("x")) in [TYPE_FLOAT, TYPE_INT] and typeof(point.get("depth")) in [TYPE_FLOAT, TYPE_INT]:
		if point.x >= 0.05 and point.x <= 0.95 and point.depth >= 0.0 and point.depth <= 1.0:
			return point
	return previous.get("placement", {}) if pos == previous.get("position") else {}

## 《活侠传》7 槽固定比例水平坐标（0.0 ~ 1.0）+ 台外候场槽 SL/SR（向下兼容旧别名）
const SLOT_POSITIONS_X: Dictionary = {
	"SL": -0.12,
	"offscreen_left": -0.12,
	"L3": 0.12,
	"far_left": 0.12,
	"L2": 0.23,
	"L1": 0.34,
	"left": 0.30,
	"M": 0.50,
	"center": 0.50,
	"R1": 0.66,
	"right": 0.70,
	"R2": 0.77,
	"R3": 0.88,
	"far_right": 0.88,
	"SR": 1.12,
	"offscreen_right": 1.12,
}

const MOOD_BUBBLES: Dictionary = {
	"affection": "heart",
	"awkward": "sweat_drop",
	"afraid": "sweat_drop",
	"surprised": "exclamation",
	"angry": "anger_vein",
	"doubt": "question_mark",
	"thinking": "ellipsis",
	"gloomy": "dark_cloud",
	"sad": "sigh_wisp",
	"bitter": "sigh_wisp",
	"happy": "sparkle",
	"proud": "sparkle",
}

const STRONG_EMOTION_PULSES: Dictionary = {
	"jump": "jump_y",
	"tremble": "shake_x",
}

const EXPRESSION_FALLBACK_CHAIN: Dictionary = {
	"neutral": ["neutral", "calm", "serious"],
	"happy": ["happy", "proud", "surprised", "neutral"],
	"affection": ["affection", "happy", "shy", "neutral"],
	"proud": ["proud", "happy", "serious", "neutral"],
	"sad": ["sad", "bitter", "gloomy", "hurt", "neutral"],
	"bitter": ["bitter", "sad", "gloomy", "awkward", "neutral"],
	"gloomy": ["gloomy", "sad", "bitter", "thinking", "neutral"],
	"hurt": ["hurt", "sad", "afraid", "bitter", "neutral"],
	"angry": ["angry", "serious", "gloomy", "neutral"],
	"serious": ["serious", "thinking", "doubt", "neutral"],
	"thinking": ["thinking", "doubt", "serious", "gloomy", "neutral"],
	"doubt": ["doubt", "thinking", "surprised", "serious", "neutral"],
	"surprised": ["surprised", "afraid", "awkward", "doubt", "neutral"],
	"afraid": ["afraid", "awkward", "hurt", "surprised", "sad", "neutral"],
	"awkward": ["awkward", "afraid", "bitter", "surprised", "sad", "neutral"],
	"shy": ["shy", "awkward", "happy", "neutral"],
}


static func compute_scene_ambient_tint(scene: Dictionary) -> Color:
	return preload("res://scripts/stage/scene_lighting.gd").tint(scene, {})

const ACTION_TWEENS: Dictionary = {
	"nod": {"dy": 12.0, "duration": 0.12},
	"shake_head": {"dx": 10.0, "oscillations": 2, "duration": 0.25},
	"bow": {"rotate_deg": 12.0, "dy": 10.0, "duration": 0.20, "hold": 0.25},
	"step_forward": {"forward_px": 45.0, "duration": 0.20},
	"step_back": {"forward_px": -40.0, "duration": 0.20},
	"turn_away": {"flip_facing": true, "duration": 0.22},
	"tremble": {"shake_px": 4.0, "duration": 0.40},
	"jump": {"dy": -35.0, "duration": 0.15},
	"fall": {"rotate_deg": 90.0, "dy": 120.0, "duration": 0.30},
	"give": {"forward_px": 24.0, "dy": -6.0, "duration": 0.22},
	"take": {"forward_px": -18.0, "dy": 4.0, "duration": 0.22},
	"sit": {"dy": 42.0, "duration": 0.25},
	"stand": {"dy": -20.0, "duration": 0.22},
	"look": {"rotate_deg": 0.9, "duration": 0.2, "hold": 0.18},
	"enter": {"forward_px": 60.0, "duration": 0.35},
	"rush_in": {"forward_px": 90.0, "duration": 0.20},
	"leave": {"forward_px": -60.0, "duration": 0.35},
	"flee": {"forward_px": -90.0, "duration": 0.20},
}
