class_name StudioDaemonClient
extends Node
## 后台静默拉起 `n2s studio` 守护进程并提供异步 JSON HTTP 请求封装（设计文档 6.9.9、6.15 节）。

signal connected(base_url: String)
signal connection_failed(reason: String)

var base_url: String = ""
var token: String = ""
var daemon_pid: int = -1
var is_ready: bool = false
var _texture_tasks: Array[int] = []


func _exit_tree() -> void:
	stop_daemon()
	for task in _texture_tasks:
		WorkerThreadPool.wait_for_task_completion(task)
	_texture_tasks.clear()


func stop_daemon() -> void:
	if daemon_pid > 0:
		# Windows 的 --owner-pid 会在宿主退出后关闭任务并清除试玩原稿。
		if OS.get_name() != "Windows" or not is_ready:
			OS.kill(daemon_pid)
		daemon_pid = -1


static func _find_python_and_root() -> Dictionary:
	var exe_dir: String = OS.get_executable_path().get_base_dir()
	var bundled_py: String = exe_dir.path_join("engine/python.exe")
	if FileAccess.file_exists(bundled_py):
		return {"python": bundled_py, "root": exe_dir}
	var env_py: String = OS.get_environment("N2S_PYTHON")
	var repo_root: String = ProjectSettings.globalize_path("res://").path_join("../..").simplify_path()
	if env_py != "" and FileAccess.file_exists(env_py):
		return {"python": env_py, "root": repo_root}
	var venv_win: String = repo_root.path_join(".venv/Scripts/python.exe")
	if FileAccess.file_exists(venv_win):
		return {"python": venv_win, "root": repo_root}
	var venv_posix: String = repo_root.path_join(".venv/bin/python")
	if FileAccess.file_exists(venv_posix):
		return {"python": venv_posix, "root": repo_root}
	return {"python": "python", "root": repo_root}


static func workspace_root(root_dir: String) -> String:
	var args := OS.get_cmdline_user_args()
	var index := args.find("--workspace-root")
	if index >= 0 and index + 1 < args.size() and args[index + 1].is_absolute_path():
		return args[index + 1].simplify_path()
	return root_dir.path_join("workspaces")


func connect_or_spawn(ext_url: String = "", ext_token: String = "") -> bool:
	if ext_url != "":
		base_url = ext_url.trim_suffix("/")
		token = ext_token
		var res: Dictionary = await request_json("GET", "/api/studio/health")
		if int(res.get("_status", 0)) == 200:
			is_ready = true
			connected.emit(base_url)
			return true
		connection_failed.emit(str(res.get("error", "Cannot reach external studio URL")))
		return false

	var info: Dictionary = _find_python_and_root()
	var py_bin: String = str(info["python"])
	var root_dir: String = str(info["root"])
	var ws_dir := workspace_root(root_dir)
	var plug_dir: String = root_dir.path_join("plugins")
	var hs_path: String = ProjectSettings.globalize_path("user://studio_handshake_%d.json" % Time.get_ticks_msec())
	if FileAccess.file_exists(hs_path):
		DirAccess.remove_absolute(hs_path)

	var args: PackedStringArray = PackedStringArray([
		"-m", "n2s.cli.main", "studio",
		"--workspace-root", ws_dir,
		"--plugins-dir", plug_dir,
		"--port", "0",
		"--handshake-file", hs_path,
	])
	if OS.get_name() == "Windows":
		args.append_array(["--owner-pid", str(OS.get_process_id())])
	daemon_pid = OS.create_process(py_bin, args, false)
	if daemon_pid <= 0:
		connection_failed.emit("无法启动内置引擎进程: " + py_bin)
		return false

	for _attempt in range(200 if root_dir == OS.get_executable_path().get_base_dir() else 80):
		if FileAccess.file_exists(hs_path):
			var fa: FileAccess = FileAccess.open(hs_path, FileAccess.READ)
			if fa != null:
				var txt: String = fa.get_as_text()
				fa.close()
				var parsed: Variant = JSON.parse_string(txt)
				if typeof(parsed) == TYPE_DICTIONARY and parsed.has("url"):
					DirAccess.remove_absolute(hs_path)
					base_url = str(parsed["url"]).trim_suffix("/")
					token = str(parsed.get("token", ""))
					is_ready = true
					connected.emit(base_url)
					return true
		await get_tree().create_timer(0.1).timeout

	connection_failed.emit("等待本地引擎握手超时")
	return false


func request_json(method: String, path: String, body: Variant = null, timeout_s: float = 0.0) -> Dictionary:
	if base_url == "":
		return {"_status": 0, "error": "Daemon not connected"}
	var http: HTTPRequest = HTTPRequest.new()
	http.timeout = timeout_s
	add_child(http)
	var headers: PackedStringArray = PackedStringArray([
		"X-N2S-Token: " + token,
		"Accept: application/json",
	])
	var payload_str: String = ""
	if body != null:
		headers.append("Content-Type: application/json; charset=utf-8")
		payload_str = JSON.stringify(body)

	var http_method: HTTPClient.Method = HTTPClient.METHOD_GET
	match method.to_upper():
		"POST": http_method = HTTPClient.METHOD_POST
		"PUT": http_method = HTTPClient.METHOD_PUT
		"DELETE": http_method = HTTPClient.METHOD_DELETE

	var err: Error = http.request(base_url + path, headers, http_method, payload_str)
	if err != OK:
		http.queue_free()
		return {"_status": 0, "error": "HTTP request init failed: %d" % err}

	var sig_res: Array = await http.request_completed
	http.queue_free()
	if int(sig_res[0]) != HTTPRequest.RESULT_SUCCESS:
		var message: String = "等待本地引擎响应超时" if int(sig_res[0]) == HTTPRequest.RESULT_TIMEOUT else "与本地引擎的连接中断"
		return {"_status": 0, "error": message}
	var resp_code: int = int(sig_res[1])
	var resp_bytes: PackedByteArray = sig_res[3]
	var parsed: Variant = JSON.parse_string(resp_bytes.get_string_from_utf8())
	if typeof(parsed) == TYPE_DICTIONARY:
		parsed["_status"] = resp_code
		return parsed
	return {"_status": resp_code, "raw": resp_bytes.get_string_from_utf8(), "error": "本地引擎返回了无法读取的结果（HTTP %d）" % resp_code}


## 默认读取 PNG。立绘库预览也接受故事包支持的 JPEG、WebP。
func request_texture(
	path: String, allow_library_formats: bool = false, require_visible_pixels: bool = false
) -> Texture2D:
	var bytes: PackedByteArray = await _request_media_bytes(path, 16 * 1024 * 1024)
	if bytes.size() < 24:
		return null
	var result: Array[Image] = []
	var task: int = WorkerThreadPool.add_task(func() -> void:
		result.append(_decode_image(bytes, allow_library_formats, require_visible_pixels))
	)
	_texture_tasks.append(task)
	while not WorkerThreadPool.is_task_completed(task):
		await get_tree().process_frame
	WorkerThreadPool.wait_for_task_completion(task)
	_texture_tasks.erase(task)
	return ImageTexture.create_from_image(result[0]) if result[0] != null else null


static func _decode_image(
	bytes: PackedByteArray, allow_library_formats: bool, require_visible_pixels: bool = false
) -> Image:
	var img: Image = Image.new()
	var image_error: Error
	if allow_library_formats and bytes[0] == 0xff and bytes[1] == 0xd8:
		image_error = img.load_jpg_from_buffer(bytes)
	elif allow_library_formats and bytes.slice(8, 12).get_string_from_ascii() == "WEBP":
		image_error = img.load_webp_from_buffer(bytes)
	else:
		image_error = img.load_png_from_buffer(bytes)
	if image_error != OK or (require_visible_pixels and not img.get_used_rect().has_area()):
		return null
	return img


func request_audio(path: String, extension: String) -> AudioStream:
	var bytes: PackedByteArray = await _request_media_bytes(path, 64 * 1024 * 1024)
	if bytes.is_empty():
		return null
	match extension.to_lower():
		"wav": return AudioStreamWAV.load_from_buffer(bytes)
		"ogg": return AudioStreamOggVorbis.load_from_buffer(bytes)
		"mp3": return AudioStreamMP3.load_from_buffer(bytes)
	return null


func _request_media_bytes(path: String, limit: int) -> PackedByteArray:
	if base_url == "":
		return PackedByteArray()
	var http: HTTPRequest = HTTPRequest.new()
	http.timeout = 15.0
	http.use_threads = true
	http.body_size_limit = limit
	add_child(http)
	var headers: PackedStringArray = PackedStringArray(["X-N2S-Token: " + token])
	if http.request(base_url + path, headers, HTTPClient.METHOD_GET) != OK:
		http.queue_free()
		return PackedByteArray()
	var sig_res: Array = await http.request_completed
	http.queue_free()
	if int(sig_res[0]) != HTTPRequest.RESULT_SUCCESS or int(sig_res[1]) != 200:
		return PackedByteArray()
	return sig_res[3]
