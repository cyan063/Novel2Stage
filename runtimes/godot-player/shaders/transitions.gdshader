shader_type canvas_item;
// 场景背景转场 Shader（支持 fade / fade_black / fade_white / dissolve / wipe_lr / wipe_rl / rule_mask 灰度规则遮罩）

uniform float progress : hint_range(0.0, 1.0) = 0.0;
uniform int mode : hint_range(0, 6) = 0; // 0=fade, 1=fade_black, 2=fade_white, 3=dissolve, 4=wipe_lr, 5=wipe_rl, 6=rule_mask
uniform float feather : hint_range(0.01, 0.25) = 0.08;
uniform sampler2D target_tex : source_color;
uniform sampler2D mask_tex : source_color;

float hash12(vec2 p) {
	vec3 p3 = fract(vec3(p.xyx) * 0.1031);
	p3 += dot(p3, p3.yzx + 33.33);
	return fract((p3.x + p3.y) * p3.z);
}

void fragment() {
	vec4 from_col = texture(TEXTURE, UV);
	vec4 to_col = texture(target_tex, UV);
	if (mode == 0) {
		COLOR = mix(from_col, to_col, progress);
	} else if (mode == 1) {
		if (progress < 0.5) {
			COLOR = mix(from_col, vec4(0.0, 0.0, 0.0, 1.0), progress * 2.0);
		} else {
			COLOR = mix(vec4(0.0, 0.0, 0.0, 1.0), to_col, (progress - 0.5) * 2.0);
		}
	} else if (mode == 2) {
		if (progress < 0.5) {
			COLOR = mix(from_col, vec4(1.0, 1.0, 1.0, 1.0), progress * 2.0);
		} else {
			COLOR = mix(vec4(1.0, 1.0, 1.0, 1.0), to_col, (progress - 0.5) * 2.0);
		}
	} else if (mode == 3) {
		float noise = hash12(UV * 256.0);
		COLOR = (noise < progress) ? to_col : from_col;
	} else if (mode == 4) {
		// wipe_lr：《活侠传》横向拉幕（左 -> 右）
		float edge = smoothstep(progress - 0.04, progress + 0.04, UV.x);
		COLOR = mix(to_col, from_col, edge);
	} else if (mode == 5) {
		// wipe_rl：横向拉幕（右 -> 左）
		float edge = smoothstep(progress - 0.04, progress + 0.04, 1.0 - UV.x);
		COLOR = mix(to_col, from_col, edge);
	} else {
		// rule_mask：L2 FXPack 灰度规则转场遮罩（黑先显、白后显，带柔和边缘羽化）
		float rule_v = texture(mask_tex, UV).r;
		float thr = progress * (1.0 + feather * 2.0) - feather;
		float w = smoothstep(rule_v - feather, rule_v + feather, thr);
		COLOR = mix(from_col, to_col, w);
	}
}
