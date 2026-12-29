extends RefCounted
## 大厅菜单注册表（设计文档 6.16.2）。
## 内置条目与第三方 addon 条目走同一条路径，大厅只按注册表渲染，不硬编码菜单。
## 前向兼容：缺失字段取默认值，未知字段忽略，未知 icon 回退 package，非法条目被丢弃并记警告。
## 安全：第三方条目只能指向 EXTERNAL_ACTIONS 白名单中的内置动作，不能携带脚本或任意回调。

const SECTION_MAIN: String = "main"
const SECTION_LIBRARY: String = "library"
const SECTION_SYSTEM: String = "system"
const SECTIONS: Array[String] = [SECTION_MAIN, SECTION_LIBRARY, SECTION_SYSTEM]
const CORE_OWNER: String = "core"
const CORE_ACTIONS: Array[String] = ["continue", "import", "shelf", "library", "play_pack", "mods", "settings", "quit"]
const EXTERNAL_ACTIONS: Array[String] = ["import", "shelf", "library", "play_pack", "mods", "settings"]
const MAX_LABEL_CHARS: int = 24
const MAX_ENTRIES: int = 32
const FALLBACK_ICON: String = "package"

var _entries: Dictionary = {}
var _order: Array[String] = []
var warnings: PackedStringArray = PackedStringArray()


static func normalize_entry(raw: Dictionary, owner: String = CORE_OWNER) -> Dictionary:
	var entry_id: String = str(raw.get("id", "")).strip_edges()
	if entry_id == "" or entry_id.length() > 64 or entry_id.find(" ") != -1:
		return {}
	var label: String = str(raw.get("label", "")).strip_edges()
	if label == "":
		return {}
	var action: String = str(raw.get("action", "")).strip_edges()
	var allowed: Array[String] = CORE_ACTIONS if owner == CORE_OWNER else EXTERNAL_ACTIONS
	if not allowed.has(action):
		return {}
	var section: String = str(raw.get("section", SECTION_MAIN))
	if not SECTIONS.has(section):
		section = SECTION_MAIN
	var icon_name: String = str(raw.get("icon", FALLBACK_ICON))
	if icon_name == "" or not UITheme.has_icon(icon_name):
		icon_name = FALLBACK_ICON
	var badge: Variant = raw.get("badge", 0)
	var badge_count: int = int(badge) if typeof(badge) in [TYPE_INT, TYPE_FLOAT] else 0
	return {
		"id": entry_id,
		"label": label.substr(0, MAX_LABEL_CHARS),
		"icon": icon_name,
		"section": section,
		"action": action,
		"order": int(raw.get("order", 100)),
		"hint": str(raw.get("hint", "")),
		"badge": maxi(0, badge_count),
		"owner": owner,
		"enabled": bool(raw.get("enabled", true)),
	}


func register(raw: Dictionary, owner: String = CORE_OWNER) -> bool:
	var entry: Dictionary = normalize_entry(raw, owner)
	if entry.is_empty():
		warnings.append("invalid home entry from '%s' ignored: %s" % [owner, str(raw.get("id", "?"))])
		return false
	if owner != CORE_OWNER:
		entry["id"] = "%s:%s" % [owner, str(entry["id"])]
	var entry_id: String = str(entry["id"])
	if not _entries.has(entry_id) and _entries.size() >= MAX_ENTRIES:
		warnings.append("home entry limit reached, ignored: %s" % entry_id)
		return false
	if not _entries.has(entry_id):
		_order.append(entry_id)
	_entries[entry_id] = entry
	return true


func unregister_owner(owner: String) -> void:
	for entry_id in _order.duplicate():
		if str(_entries[entry_id]["owner"]) == owner:
			_entries.erase(entry_id)
			_order.erase(entry_id)


func update_entry(entry_id: String, fields: Dictionary) -> void:
	if not _entries.has(entry_id):
		return
	var entry: Dictionary = _entries[entry_id]
	if fields.has("hint"):
		entry["hint"] = str(fields["hint"])
	if fields.has("badge"):
		entry["badge"] = maxi(0, int(fields["badge"]))
	if fields.has("enabled"):
		entry["enabled"] = bool(fields["enabled"])


func get_entry(entry_id: String) -> Dictionary:
	return _entries.get(entry_id, {})


func has_entry(entry_id: String) -> bool:
	return _entries.has(entry_id)


func entries_in(section: String) -> Array[Dictionary]:
	var out: Array[Dictionary] = []
	for entry_id in _order:
		var entry: Dictionary = _entries[entry_id]
		if str(entry["section"]) == section:
			out.append(entry)
	out.sort_custom(func(a: Dictionary, b: Dictionary) -> bool:
		if int(a["order"]) == int(b["order"]):
			return str(a["id"]) < str(b["id"])
		return int(a["order"]) < int(b["order"])
	)
	return out
