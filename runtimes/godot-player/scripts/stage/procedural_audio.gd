class_name ProceduralAudio
extends RefCounted
## 零外部依赖 16-bit PCM 程序化声效与环境白噪音合成器（懒加载内存缓存）。

const MIX_RATE: int = 22050
static var _cache: Dictionary = {}


static func get_sfx(kind: String) -> AudioStreamWAV:
	if _cache.has(kind):
		return _cache[kind]
	var stream: AudioStreamWAV = null
	match kind:
		"ui_hover":
			stream = _synth_tone(0.038, 880.0, 1174.0, 0.16)
		"ui_click":
			stream = _synth_tone(0.075, 523.25, 659.25, 0.28)
		"ui_cancel":
			stream = _synth_tone(0.085, 440.0, 329.63, 0.24)
		"type_tick":
			stream = _synth_tick()
		"eyecatch":
			stream = _synth_chord([261.63, 329.63, 392.00, 523.25], 0.85, 0.22)
		"choice":
			stream = _synth_chord([392.00, 587.33, 783.99], 0.28, 0.22)
		_:
			stream = _synth_tone(0.05, 600.0, 600.0, 0.18)
	_cache[kind] = stream
	return stream


# Original synthesized interjection samples are dedicated to the public domain (CC0-1.0).
static func interjection(expression: String, profile: String) -> AudioStreamWAV:
	if expression not in ["angry", "surprised", "sad", "happy"]:
		return null
	var pitch := 155.0
	if "少女" in profile or "女孩" in profile:
		pitch = 245.0
	elif "老人" in profile or "苍老" in profile:
		pitch = 112.0
	elif "沉稳" in profile or "中年" in profile:
		pitch = 128.0
	var key := "voice_%s_%s" % [pitch, expression]
	if _cache.has(key):
		return _cache[key]
	var duration := float({"angry": 0.22, "surprised": 0.28, "sad": 0.52, "happy": 0.42}[expression])
	var samples := PackedFloat32Array()
	samples.resize(int(duration * MIX_RATE))
	var phase := 0.0
	var rng := RandomNumberGenerator.new()
	rng.seed = hash(key)
	for i in range(samples.size()):
		var t := float(i) / samples.size()
		var rise := 0.65 * t if expression == "surprised" else -0.32 * t
		phase += TAU * pitch * (1.12 + rise) / MIX_RATE
		var envelope := sin(PI * t)
		if expression == "happy":
			envelope *= pow(sin(TAU * t), 2)
		var breath := rng.randf_range(-0.12, 0.12) * t if expression == "sad" else 0.0
		var vowel := 0.16 * sin(phase) + 0.09 * sin(2 * phase) + 0.05 * sin(4 * phase)
		samples[i] = envelope * (vowel + breath)
	_cache[key] = _pack_pcm16(samples, false)
	return _cache[key]


static func get_ambient_loop(kind: String) -> AudioStreamWAV:
	var key: String = "amb_" + kind
	if _cache.has(key):
		return _cache[key]
	var dur: float = 2.4
	var total: int = int(dur * float(MIX_RATE))
	var samples: PackedFloat32Array = PackedFloat32Array()
	samples.resize(total)
	var rng: RandomNumberGenerator = RandomNumberGenerator.new()
	rng.seed = hash(key)
	var lp1: float = 0.0
	var lp2: float = 0.0
	var alpha: float = 0.08 if kind == "rain" else (0.025 if kind == "wind" else 0.035)
	for i in range(total):
		var t: float = float(i) / float(MIX_RATE)
		var wn: float = rng.randf_range(-1.0, 1.0)
		lp1 += alpha * (wn - lp1)
		lp2 += alpha * (lp1 - lp2)
		var lfo: float = 0.72 + 0.28 * sin(TAU * t / dur)
		var v: float = lp2 * lfo * (0.34 if kind == "rain" else 0.24)
		if kind == "rain" and rng.randf() < 0.0035:
			v += rng.randf_range(-0.18, 0.18)
		elif kind == "night":
			var chirp_env: float = maxf(0.0, sin(TAU * 2.0 * t / dur))
			v = lp2 * 0.10 + sin(TAU * 3950.0 * t) * sin(TAU * 18.0 * t) * (chirp_env * chirp_env) * 0.022
		elif kind == "calm":
			v = lp2 * 0.09
		samples[i] = clampf(v, -0.95, 0.95)
	# 首尾 15% 交叉淡化实现无缝循环
	var fade_n: int = int(float(total) * 0.15)
	for i in range(fade_n):
		var w: float = float(i) / float(fade_n)
		var tail_idx: int = total - fade_n + i
		var mixed: float = samples[i] * w + samples[tail_idx] * (1.0 - w)
		samples[i] = mixed
		samples[tail_idx] = mixed
	var wav: AudioStreamWAV = _pack_pcm16(samples, true)
	_cache[key] = wav
	return wav


static func _synth_tone(dur: float, f0: float, f1: float, amp: float) -> AudioStreamWAV:
	var n: int = maxi(64, int(dur * float(MIX_RATE)))
	var arr: PackedFloat32Array = PackedFloat32Array()
	arr.resize(n)
	var phase: float = 0.0
	for i in range(n):
		var p: float = float(i) / float(n)
		var freq: float = lerpf(f0, f1, p)
		phase += TAU * freq / float(MIX_RATE)
		var env: float = sin(minf(1.0, p * 8.0) * PI * 0.5) * pow(1.0 - p, 2.1)
		arr[i] = (sin(phase) * 0.78 + sin(phase * 2.0) * 0.22) * env * amp
	return _pack_pcm16(arr, false)


static func _synth_tick() -> AudioStreamWAV:
	var n: int = int(0.022 * float(MIX_RATE))
	var arr: PackedFloat32Array = PackedFloat32Array()
	arr.resize(n)
	var rng: RandomNumberGenerator = RandomNumberGenerator.new()
	rng.seed = 20261130
	var lp: float = 0.0
	for i in range(n):
		var p: float = float(i) / float(n)
		var t: float = float(i) / float(MIX_RATE)
		lp += 0.24 * (rng.randf_range(-1.0, 1.0) - lp)
		var env: float = pow(1.0 - p, 3.2)
		arr[i] = (lp * 0.55 + sin(TAU * 420.0 * t) * 0.45) * env * 0.14
	return _pack_pcm16(arr, false)


static func _synth_chord(freqs: Array, dur: float, amp: float) -> AudioStreamWAV:
	var n: int = int(dur * float(MIX_RATE))
	var arr: PackedFloat32Array = PackedFloat32Array()
	arr.resize(n)
	var inv_cnt: float = 1.0 / maxf(1.0, float(freqs.size()))
	for i in range(n):
		var p: float = float(i) / float(n)
		var t: float = float(i) / float(MIX_RATE)
		var env: float = minf(1.0, p * 14.0) * pow(1.0 - p, 1.85)
		var s: float = 0.0
		for f in freqs:
			s += sin(TAU * float(f) * t)
		arr[i] = s * inv_cnt * env * amp
	return _pack_pcm16(arr, false)


static func _pack_pcm16(samples: PackedFloat32Array, loop: bool) -> AudioStreamWAV:
	var bytes: PackedByteArray = PackedByteArray()
	bytes.resize(samples.size() * 2)
	for i in range(samples.size()):
		var iv: int = clampi(int(round(samples[i] * 32767.0)), -32768, 32767)
		bytes.encode_s16(i * 2, iv)
	var wav: AudioStreamWAV = AudioStreamWAV.new()
	wav.format = AudioStreamWAV.FORMAT_16_BITS
	wav.mix_rate = MIX_RATE
	wav.stereo = false
	wav.data = bytes
	if loop:
		wav.loop_mode = AudioStreamWAV.LOOP_FORWARD
		wav.loop_begin = 0
		wav.loop_end = samples.size() - 1
	return wav
