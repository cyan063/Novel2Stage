class_name WorkshopPages
extends RefCounted
## 作品工坊页面注册表（设计文档 6.16.2）。
## 页面栏由注册表渲染：内置页面与 addon/Mod 页面走同一条路径。
## 前向兼容：缺字段取默认值，未知字段忽略，未知 icon 回退 package；
## 第三方页面不能覆盖或删除内置页面，且最多 MAX_EXTENSION_PAGES 个，只能挂载 Control（不得携带脚本路径）。

const CORE_OWNER: String = "core"
const MAX_EXTENSION_PAGES: int = 6
const FALLBACK_ICON: String = "package"
const CORE_PAGES: Array[String] = ["overview", "plan", "chapters", "characters", "assets", "stage"]
# 暂停发布探索编辑入口，旧作品仍可回放。
const EXPLORATION_ENABLED := false

var _pages: Dictionary = {}
var _order: Array[String] = []
var warnings: PackedStringArray = PackedStringArray()


## 首版保留旧工程设置，方案编辑器仅供源码开发时显式启用。
static func work_plan_enabled() -> bool:
	return OS.has_feature("editor") and OS.get_cmdline_user_args().has("--experimental-work-plan")


static func normalize_page(raw: Dictionary, owner: String = CORE_OWNER) -> Dictionary:
	var page_id: String = str(raw.get("id", "")).strip_edges()
	var title: String = str(raw.get("title", "")).strip_edges()
	if page_id == "" or page_id.length() > 48 or page_id.find(" ") != -1 or title == "":
		return {}
	var icon_name: String = str(raw.get("icon", FALLBACK_ICON))
	if icon_name == "" or not UITheme.has_icon(icon_name):
		icon_name = FALLBACK_ICON
	return {
		"id": page_id if owner == CORE_OWNER else "%s:%s" % [owner, page_id],
		"title": title.substr(0, 8),
		"icon": icon_name,
		"order": int(raw.get("order", 100)),
		"owner": owner,
		"hint": str(raw.get("hint", "")),
		"badge": 0,
		"locked": bool(raw.get("locked", false)),
		"lock_reason": str(raw.get("lock_reason", "")),
	}


func register(raw: Dictionary, owner: String = CORE_OWNER) -> bool:
	var page: Dictionary = normalize_page(raw, owner)
	if page.is_empty():
		warnings.append("invalid workshop page from '%s' ignored: %s" % [owner, str(raw.get("id", "?"))])
		return false
	var page_id: String = str(page["id"])
	if owner != CORE_OWNER and _extension_count() >= MAX_EXTENSION_PAGES and not _pages.has(page_id):
		warnings.append("workshop extension page limit reached: %s" % page_id)
		return false
	if not _pages.has(page_id):
		_order.append(page_id)
	_pages[page_id] = page
	return true


func unregister_owner(owner: String) -> void:
	for page_id in _order.duplicate():
		if str(_pages[page_id]["owner"]) == owner:
			_pages.erase(page_id)
			_order.erase(page_id)


func _extension_count() -> int:
	var n: int = 0
	for page_id in _order:
		if str(_pages[page_id]["owner"]) != CORE_OWNER:
			n += 1
	return n


func set_locked(page_id: String, locked: bool, reason: String = "") -> void:
	if _pages.has(page_id):
		_pages[page_id]["locked"] = locked
		_pages[page_id]["lock_reason"] = reason


func set_badge(page_id: String, count: int) -> void:
	if _pages.has(page_id):
		_pages[page_id]["badge"] = maxi(0, count)


func has_page(page_id: String) -> bool:
	return _pages.has(page_id)


func get_page(page_id: String) -> Dictionary:
	return _pages.get(page_id, {})


func ordered() -> Array[Dictionary]:
	var out: Array[Dictionary] = []
	for page_id in _order:
		out.append(_pages[page_id])
	out.sort_custom(func(a: Dictionary, b: Dictionary) -> bool:
		if int(a["order"]) == int(b["order"]):
			return str(a["id"]) < str(b["id"])
		return int(a["order"]) < int(b["order"])
	)
	return out
