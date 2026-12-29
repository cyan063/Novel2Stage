class_name AudioDirector
extends Node
## 双通道 BGM、环境音平滑混音、内置程序化声效兜底与 8 通道 SFX 池。

const ProceduralAudioScript = preload("res://scripts/stage/procedural_audio.gd")
const MAX_SFX_CHANNELS: int = 8

var current_bgm: String = ""
var current_ambient: String = ""
var current_synth_ambient: String = ""
var master_volume: float = 1.0
var bgm_volume: float = 0.80
var ambient_volume: float = 0.65
var sfx_volume: float = 0.85
var voice_volume: float = 0.95
var type_sfx_enabled: bool = true
var is_studio_audio: bool = false
var active_sfx_queue: Array[String] = []

var _loader: Node = null
var _pkg: Dictionary = {}
var _bgm_player: AudioStreamPlayer
var _bgm_outgoing: AudioStreamPlayer
var _bgm_tween: Tween
var _bgm_mix: float = 1.0
var _bgm_outgoing_gain: float = 0.0
var _amb_player: AudioStreamPlayer
var _amb_tween: Tween
var _voice_player: AudioStreamPlayer
var _duck_tween: Tween
var _duck_db := 0.0
var _sfx_players: Array[AudioStreamPlayer] = []
var _theme_sfx: Dictionary = {}
var _sfx_cursor: int = 0
var _last_tick_ms: int = 0
var _rng: RandomNumberGenerator = RandomNumberGenerator.new()


func _ready() -> void:
	_rng.randomize()
	_bgm_player = AudioStreamPlayer.new()
	add_child(_bgm_player)
	_bgm_outgoing = AudioStreamPlayer.new()
	add_child(_bgm_outgoing)
	_amb_player = AudioStreamPlayer.new()
	add_child(_amb_player)
	_voice_player = AudioStreamPlayer.new()
	_voice_player.finished.connect(_duck_music.bind(false))
	add_child(_voice_player)
	for _i in range(MAX_SFX_CHANNELS):
		var sp: AudioStreamPlayer = AudioStreamPlayer.new()
		add_child(sp)
		_sfx_players.append(sp)


func bind_package(loader: Node, pkg: Dictionary) -> void:
	_loader = loader
	_pkg = pkg


func apply_volume_settings() -> void:
	_set_bgm_mix(_bgm_mix)
	if _amb_player != null and _amb_player.playing:
		_amb_player.volume_db = linear_to_db(clampf(master_volume * ambient_volume, 0.0005, 1.0))


func stop_all_audio() -> void:
	stop_bgm(0.0)
	stop_ambient(0.2)
	stop_voice()
	current_synth_ambient = ""
	for sp in _sfx_players:
		if sp != null:
			sp.stop()


func play_bgm(asset_id: String, fade: float = 0.6) -> void:
	if asset_id in ["", "silent", "bgm.silence"]:
		stop_bgm(fade)
		return
	if current_bgm == asset_id:
		return
	if _loader == null:
		# StoryRunner replays the manifest without decoding audio.
		var row: Dictionary = _pkg.get("assets_by_id", {}).get(asset_id, {})
		if row.get("file") and row.get("resolver") != "placeholder":
			current_bgm = asset_id
		return
	if _bgm_player == null:
		return
	var stream: AudioStream = _loader.load_audio_by_asset_id(_pkg, asset_id)
	if stream == null:
		return
	var same_track: bool = _is_same_music_file(current_bgm, asset_id)
	current_bgm = asset_id
	if same_track or DisplayServer.get_name() == "headless":
		return
	_switch_bgm(_looped(stream), fade)


static func _looped(stream: AudioStream) -> AudioStream:
	var loop_stream: AudioStream = stream.duplicate()
	if loop_stream is AudioStreamWAV:
		if loop_stream.loop_mode == AudioStreamWAV.LOOP_DISABLED:
			loop_stream.loop_mode = AudioStreamWAV.LOOP_FORWARD
			loop_stream.loop_end = roundi(loop_stream.get_length() * loop_stream.mix_rate)
	elif loop_stream is AudioStreamOggVorbis or loop_stream is AudioStreamMP3:
		loop_stream.loop = true
	return loop_stream


func _is_same_music_file(from_id: String, to_id: String) -> bool:
	if from_id == "" or not _pkg.get("mod_layers_desc", []).is_empty():
		return false
	var assets: Dictionary = _pkg.get("assets_by_id", {})
	var current_hash: String = str(assets.get(from_id, {}).get("sha256", ""))
	return current_hash != "" and current_hash == assets.get(to_id, {}).get("sha256")


func stop_bgm(fade: float = 0.6) -> void:
	if current_bgm == "" and fade > 0.0:
		return
	current_bgm = ""
	if _bgm_player != null and DisplayServer.get_name() != "headless":
		_switch_bgm(null, fade)


func _switch_bgm(stream: AudioStream, fade: float) -> void:
	if _bgm_tween != null:
		_bgm_tween.kill()
	_bgm_outgoing.stop()
	var previous: AudioStreamPlayer = _bgm_player
	_bgm_player = _bgm_outgoing
	_bgm_outgoing = previous
	_bgm_outgoing_gain = _bgm_mix
	_bgm_player.stream = stream
	_set_bgm_mix(0.0 if fade > 0.0 else 1.0)
	if stream != null:
		_bgm_player.play()
	if fade <= 0.0:
		_bgm_outgoing.stop()
		return
	_bgm_tween = create_tween()
	_bgm_tween.tween_method(_set_bgm_mix, 0.0, 1.0, fade)
	_bgm_tween.tween_callback(_bgm_outgoing.stop)


func _set_bgm_mix(value: float) -> void:
	_bgm_mix = value
	if _bgm_player == null:
		return
	var gain: float = master_volume * bgm_volume * db_to_linear(_duck_db)
	_bgm_player.volume_db = linear_to_db(clampf(gain * value, 0.00001, 1.0))
	_bgm_outgoing.volume_db = linear_to_db(clampf(gain * _bgm_outgoing_gain * (1.0 - value), 0.00001, 1.0))


func play_ambient(asset_id: String, fade: float = 0.6) -> void:
	var row: Dictionary = _pkg.get("assets_by_id", {}).get(asset_id, {})
	if asset_id in ["", "silent"] or row.get("resolver") == "placeholder":
		stop_ambient(fade)
		return
	if current_ambient == asset_id and _amb_player != null and _amb_player.playing:
		return
	current_ambient = asset_id
	current_synth_ambient = ""
	if _loader != null and _amb_player != null and DisplayServer.get_name() != "headless":
		var st: AudioStream = _loader.load_audio_by_asset_id(_pkg, asset_id)
		if st == null:
			stop_ambient()
			return
		_start_amb_stream(_looped(st), fade)


func stop_ambient(_fade: float = 0.6) -> void:
	current_ambient = ""
	current_synth_ambient = ""
	if _amb_tween != null:
		_amb_tween.kill()
	if _amb_player != null:
		_amb_player.stop()


func sync_scene_atmosphere_audio(weather: String, time_of_day: String) -> void:
	if DisplayServer.get_name() == "headless" or _amb_player == null:
		return
	# 若包内真实环境音已在播放，则不覆盖
	if current_ambient != "" and _amb_player.playing and current_synth_ambient == "":
		return
	var kind: String = "calm"
	if weather in ["rain", "heavy_rain", "storm"]:
		kind = "rain"
	elif weather in ["snow", "fog"]:
		kind = "wind"
	elif time_of_day in ["night", "late_night", "dusk"]:
		kind = "night"
	if current_synth_ambient == kind and _amb_player.playing:
		return
	current_synth_ambient = kind
	var loop_st: AudioStreamWAV = ProceduralAudioScript.get_ambient_loop(kind)
	_start_amb_stream(loop_st, 0.75)


func _start_amb_stream(st: AudioStream, fade: float) -> void:
	if _amb_player == null or st == null:
		return
	if _amb_tween != null:
		_amb_tween.kill()
	_amb_player.stream = st
	var target_db: float = linear_to_db(clampf(master_volume * ambient_volume, 0.0005, 1.0))
	_amb_player.volume_db = target_db if fade <= 0.0 else -38.0
	_amb_player.play()
	if fade > 0.0:
		_amb_tween = create_tween()
		_amb_tween.tween_property(_amb_player, "volume_db", target_db, fade)


func trigger_sfx(asset_id: String) -> void:
	if asset_id == "" or asset_id == "silent":
		return
	if active_sfx_queue.size() >= MAX_SFX_CHANNELS:
		active_sfx_queue.pop_front()
	active_sfx_queue.append(asset_id)
	if _loader != null and not _sfx_players.is_empty() and DisplayServer.get_name() != "headless":
		var st: AudioStream = _loader.load_audio_by_asset_id(_pkg, asset_id)
		if st != null:
			_play_on_sfx_pool(st, 1.0, 1.0)
		else:
			_play_theme_sfx("ui_click", 0.03)


func apply_theme_sfx(spec: Dictionary, loader: Node = null, pkg: Dictionary = {}) -> void:
	_theme_sfx.clear()
	var assets: Dictionary = spec.get("assets", {}) if typeof(spec.get("assets")) == TYPE_DICTIONARY else {}
	var base_dir: String = str(spec.get("dir", ""))
	var key_map: Dictionary = {
		"sfx_hover": "ui_hover", "sfx_click": "ui_click", "sfx_cancel": "ui_cancel",
		"sfx_eyecatch": "eyecatch", "sfx_choice": "choice",
	}
	for ak in key_map.keys():
		var rel: String = str(assets.get(ak, ""))
		if rel == "" or rel.find("..") != -1:
			continue
		var st_cand: AudioStream = null
		if loader != null and not pkg.is_empty() and loader.has_method("load_audio_rel"):
			st_cand = loader.load_audio_rel(pkg, rel)
		if st_cand == null and base_dir != "":
			st_cand = _load_disk_audio(base_dir.path_join(rel))
		if st_cand != null:
			_theme_sfx[str(key_map[ak])] = st_cand


static func _load_disk_audio(full_path: String) -> AudioStream:
	if not FileAccess.file_exists(full_path):
		return null
	var buf: PackedByteArray = FileAccess.get_file_as_bytes(full_path)
	if buf.is_empty():
		return null
	var ext: String = full_path.get_extension().to_lower()
	if ext == "wav":
		return AudioStreamWAV.load_from_buffer(buf)
	if ext == "ogg":
		return AudioStreamOggVorbis.load_from_buffer(buf)
	if ext == "mp3":
		return AudioStreamMP3.load_from_buffer(buf)
	return null


func _duck_music(active: bool) -> void:
	if _duck_tween:
		_duck_tween.kill()
	_duck_tween = create_tween()
	_duck_tween.tween_method(_set_duck, _duck_db, -5.0 if active else 0.0, 0.12 if active else 0.35)


func _set_duck(value: float) -> void:
	_duck_db = value
	_set_bgm_mix(_bgm_mix)


func play_voice_stream(st: AudioStream) -> void:
	if _voice_player == null or DisplayServer.get_name() == "headless":
		return
	_voice_player.stop()
	if st != null and voice_volume > 0.01 and master_volume > 0.01:
		_voice_player.stream = st
		_voice_player.volume_db = linear_to_db(clampf(master_volume * voice_volume, 0.0005, 1.0))
		_voice_player.play()
	_duck_music(_voice_player.playing)


func stop_voice() -> void:
	if _voice_player != null:
		_voice_player.stop()
		if _duck_db != 0.0 or (_duck_tween and _duck_tween.is_running()):
			_duck_music(false)


func play_ui_sfx(kind: String, pitch_jitter: float = 0.03) -> void:
	var enabled: bool = UITheme.studio_interaction_sfx_enabled if is_studio_audio else UITheme.game_interaction_sfx_enabled
	if not enabled and kind in ["ui_click", "ui_hover", "ui_cancel"]:
		return
	_play_theme_sfx(kind, pitch_jitter)


func _play_theme_sfx(kind: String, pitch_jitter: float) -> void:
	if DisplayServer.get_name() == "headless" or _sfx_players.is_empty() or sfx_volume <= 0.01 or master_volume <= 0.01:
		return
	var st: AudioStream = _theme_sfx.get(kind) if _theme_sfx.has(kind) else ProceduralAudioScript.get_sfx(kind)
	var pitch: float = 1.0 + _rng.randf_range(-pitch_jitter, pitch_jitter)
	_play_on_sfx_pool(st, pitch, 0.85)


func play_type_tick() -> void:
	if not type_sfx_enabled or DisplayServer.get_name() == "headless":
		return
	var now: int = Time.get_ticks_msec()
	if now - _last_tick_ms < 58:
		return
	_last_tick_ms = now
	if _sfx_players.is_empty() or sfx_volume <= 0.01 or master_volume <= 0.01:
		return
	var st: AudioStreamWAV = ProceduralAudioScript.get_sfx("type_tick")
	_play_on_sfx_pool(st, _rng.randf_range(0.94, 1.08), 0.55)


func _play_on_sfx_pool(st: AudioStream, pitch: float, gain_mul: float) -> void:
	if st == null or _sfx_players.is_empty():
		return
	var p: AudioStreamPlayer = _sfx_players[_sfx_cursor % _sfx_players.size()]
	_sfx_cursor += 1
	p.stream = st
	p.pitch_scale = pitch
	p.volume_db = linear_to_db(clampf(master_volume * sfx_volume * gain_mul, 0.0005, 1.0))
	p.play()
