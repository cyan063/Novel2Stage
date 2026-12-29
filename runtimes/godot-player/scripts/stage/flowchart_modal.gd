class_name FlowchartModal
extends UIModal
## 可视化「章节与命运流程图」（DAG 自动拓扑布局 + S 形贝塞尔发光连线 + 场景/抉择点一键跳转）。

signal scene_jump_requested(scene_id: String)
signal checkpoint_jump_requested(cp_key: String)

const CARD_W: float = 304.0
const COL_GAP: float = 76.0
const ROW_GAP: float = 26.0
const PAD_X: float = 44.0
const PAD_Y: float = 40.0

const TIME_LABELS: Dictionary = {
	"dawn": "黎明", "morning": "清晨", "noon": "正午",
	"afternoon": "午后", "dusk": "黄昏", "night": "深夜", "unknown": ""
}
const WEATHER_LABELS: Dictionary = {
	"clear": "晴", "overcast": "阴", "rain": "雨", "heavy_rain": "暴雨",
	"snow": "雪", "fog": "雾", "storm": "雷暴", "unknown": ""
}


class _FlowCanvas extends Control:
	var edges: Array[Dictionary] = []

	func _draw() -> void:
		for e in edges:
			var p0: Vector2 = e["from"]
			var p3: Vector2 = e["to"]
			var unlocked: bool = bool(e.get("unlocked", false))
			var is_if: bool = bool(e.get("is_if", false))
			var dx: float = maxf(36.0, absf(p3.x - p0.x) * 0.5)
			var p1: Vector2 = p0 + Vector2(dx, 0.0)
			var p2: Vector2 = p3 - Vector2(dx, 0.0)
			var pts: PackedVector2Array = PackedVector2Array()
			var segs: int = 24
			for i in range(segs + 1):
				var t: float = float(i) / float(segs)
				var omt: float = 1.0 - t
				var pt: Vector2 = (
					omt * omt * omt * p0
					+ 3.0 * omt * omt * t * p1
					+ 3.0 * omt * t * t * p2
					+ t * t * t * p3
				)
				pts.append(pt)
			var main_col: Color = UITheme.col("text_muted", 0.42)
			if unlocked:
				main_col = UITheme.col("info") if is_if else UITheme.col("accent")
				var glow_col: Color = Color(main_col.r, main_col.g, main_col.b, 0.18)
				draw_polyline(pts, glow_col, 7.0, true)
			draw_polyline(pts, main_col, 2.6 if unlocked else 1.8, true)
			draw_circle(p0, 4.0, main_col)
			draw_circle(p3, 4.5, main_col)


var _stats_lbl: Label
var _scroll: ScrollContainer
var _canvas: _FlowCanvas
var _audio_ref: Node = null
var _dragging: bool = false


func _init() -> void:
	super._init("章节与命运轨迹", "", "git-branch", Vector2(1500, 840))
	_build_shell()


func bind_audio(a: Node) -> void:
	_audio_ref = a


func _build_shell() -> void:
	var legend: HBoxContainer = HBoxContainer.new()
	legend.add_theme_constant_override("separation", UITheme.space(3))
	_stats_lbl = UITheme.label("", "text_muted", "font_size_hud")
	_stats_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	legend.add_child(_stats_lbl)
	legend.add_child(UIChip.new("金线 · 原著轨迹", "accent"))
	legend.add_child(UIChip.new("青线 · IF 改命线", "info"))
	legend.add_child(UIChip.new("暗卡 · 未踏足", "neutral", "lock"))
	body.add_child(legend)

	var inner_bg: UIPanel = UIPanel.new("inset")
	inner_bg.size_flags_vertical = Control.SIZE_EXPAND_FILL
	inner_bg.extra = {"pad_h": 0.0, "pad_v": 0.0}
	body.add_child(inner_bg)

	_scroll = ScrollContainer.new()
	_scroll.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_scroll.gui_input.connect(_on_scroll_drag_input)
	inner_bg.add_child(_scroll)

	_canvas = _FlowCanvas.new()
	_scroll.add_child(_canvas)


func _on_scroll_drag_input(ev: InputEvent) -> void:
	if ev is InputEventMouseButton and ev.button_index == MOUSE_BUTTON_LEFT:
		_dragging = ev.pressed
	elif ev is InputEventMouseMotion and _dragging:
		_scroll.scroll_horizontal -= int(ev.relative.x)
		_scroll.scroll_vertical -= int(ev.relative.y)


func open_flowchart(pkg: Dictionary, tracker: RefCounted, curr_scene_id: String) -> void:
	for ch in _canvas.get_children():
		ch.queue_free()
	_canvas.edges.clear()

	var scenes: Dictionary = pkg.get("scenes", {})
	if scenes.is_empty():
		open()
		return

	var graph: Dictionary = _extract_graph(pkg)
	var columns: Array = _compute_columns(pkg, graph["adj"])
	var locs: Dictionary = pkg.get("locations_by_id", {})
	var sorted_sids: Array = scenes.keys()
	sorted_sids.sort()

	var total_opts: int = int(graph["total_options"])
	var chosen_cnt: int = 0
	for oid in graph["all_option_ids"]:
		if tracker.chosen_options.has(str(oid)):
			chosen_cnt += 1
	var vis_cnt: int = 0
	for sid in scenes.keys():
		if tracker.visited_scenes.has(str(sid)):
			vis_cnt += 1
	var pct: int = int(round(100.0 * float(vis_cnt) / maxf(1.0, float(scenes.size()))))
	var branch_str: String = ("  ·  已探索命运分支 %d / %d" % [chosen_cnt, total_opts]) if total_opts > 0 else ""
	_stats_lbl.text = "探索完成度：%d / %d 幕 (%d%%)%s" % [vis_cnt, scenes.size(), pct, branch_str]

	var cards_by_sid: Dictionary = {}
	var col_cards: Array = []
	for col_arr in columns:
		var c_list: Array = []
		for sid in col_arr:
			var act_idx: int = sorted_sids.find(sid) + 1
			var card: PanelContainer = _build_scene_card(
				str(sid), act_idx, scenes[sid], locs, tracker, str(sid) == curr_scene_id
			)
			_canvas.add_child(card)
			cards_by_sid[str(sid)] = card
			c_list.append({"sid": str(sid), "card": card})
		col_cards.append(c_list)

	open()
	call_deferred("_layout_and_connect", col_cards, cards_by_sid, graph["edge_meta"], tracker, curr_scene_id)


static func _extract_graph(pkg: Dictionary) -> Dictionary:
	var scenes: Dictionary = pkg.get("scenes", {})
	var adj: Dictionary = {}
	var edge_meta: Array[Dictionary] = []
	var all_opt_ids: Array[String] = []

	for raw_sid in scenes.keys():
		var sid: String = str(raw_sid)
		adj[sid] = []
		var sc: Dictionary = scenes[sid]
		for edge in sc.get("next", []):
			if typeof(edge) == TYPE_DICTIONARY:
				var dst: String = str(edge.get("to", ""))
				if dst != "" and scenes.has(dst) and not (adj[sid] as Array).has(dst):
					(adj[sid] as Array).append(dst)
					var cond_s: String = str(edge.get("condition", "")) if edge.get("condition") != null else ""
					edge_meta.append({"from": sid, "to": dst, "is_if": cond_s != ""})

		var blocks: Array = sc.get("blocks", [])
		for b in blocks:
			if typeof(b) == TYPE_DICTIONARY and str(b.get("type", "")) == "choice":
				for opt in b.get("options", []):
					if typeof(opt) != TYPE_DICTIONARY:
						continue
					var oid: String = str(opt.get("id", ""))
					if oid != "" and not all_opt_ids.has(oid):
						all_opt_ids.append(oid)
					var opt_to: String = str(opt.get("to", "")) if opt.get("to") != null else ""
					if opt_to != "" and scenes.has(opt_to) and not (adj[sid] as Array).has(opt_to):
						(adj[sid] as Array).append(opt_to)
						edge_meta.append({
							"from": sid, "to": opt_to,
							"is_if": str(opt.get("lineage", "")) != "canon",
						})
	return {
		"adj": adj,
		"edge_meta": edge_meta,
		"total_options": all_opt_ids.size(),
		"all_option_ids": all_opt_ids,
	}


static func _compute_columns(pkg: Dictionary, adj: Dictionary) -> Array:
	var scenes: Dictionary = pkg.get("scenes", {})
	var entry: String = str(pkg.get("manifest", {}).get("entry_scene", "sc_0001"))
	var sorted_sids: Array = scenes.keys()
	sorted_sids.sort()
	if not scenes.has(entry) and not sorted_sids.is_empty():
		entry = str(sorted_sids[0])

	var depth: Dictionary = {entry: 0}
	var queue: Array[String] = [entry]
	while not queue.is_empty():
		var u: String = queue.pop_front()
		var du: int = int(depth.get(u, 0))
		for v in adj.get(u, []):
			var vs: String = str(v)
			if not depth.has(vs):
				depth[vs] = du + 1
				queue.append(vs)

	var max_d: int = 0
	for k in depth.keys():
		max_d = maxi(max_d, int(depth[k]))
	for raw_sid in sorted_sids:
		var s: String = str(raw_sid)
		if not depth.has(s):
			max_d += 1
			depth[s] = max_d

	var cols: Array = []
	cols.resize(max_d + 1)
	for i in range(max_d + 1):
		cols[i] = []
	for raw_sid in sorted_sids:
		var s2: String = str(raw_sid)
		(cols[int(depth[s2])] as Array).append(s2)
	var non_empty: Array = []
	for c in cols:
		if not (c as Array).is_empty():
			non_empty.append(c)
	return non_empty


static func _scene_card_style(visited: bool, is_current: bool) -> Dictionary:
	if is_current:
		return {"bw_left": 6, "bg": UITheme.col("accent", 0.14), "border": UITheme.col("accent")}
	if visited:
		return {"bw_left": 5, "bg": UITheme.col("bg_elevated", 0.96), "border": UITheme.col("accent", 0.55)}
	return {"bw_left": 3, "bg": UITheme.col("bg_panel", 0.7), "border": UITheme.col("border", 0.9)}


func _build_scene_card(
	sid: String, act_idx: int, sc: Dictionary, locs: Dictionary,
	tracker: RefCounted, is_current: bool
) -> PanelContainer:
	var visited: bool = tracker.visited_scenes.has(sid)
	var card: UIPanel = UIPanel.new("card")
	card.custom_minimum_size = Vector2(UITheme.px(CARD_W), 0)

	card.extra = func() -> Dictionary:
		return _scene_card_style(visited, is_current)

	var vb: VBoxContainer = VBoxContainer.new()
	vb.add_theme_constant_override("separation", UITheme.space(1.5))
	card.add_child(vb)

	var top_r: HBoxContainer = HBoxContainer.new()
	var tl: String = str(sc.get("timeline", "present"))
	var tl_tag: String = " · 追忆" if tl == "flashback" else (" · 幻境" if tl == "imagined" else "")
	var act_l: Label = UITheme.label(
		("第 %d 幕%s" % [act_idx, tl_tag]) if visited else ("第 %d 幕 · 迷雾" % act_idx),
		"accent" if visited else "text_muted", "font_size_hud")
	act_l.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	top_r.add_child(act_l)
	if is_current:
		top_r.add_child(UIChip.new("当前所在", "accent", "map-pin"))
	vb.add_child(top_r)

	var raw_t: String = str(sc.get("title", "")) if sc.get("title") != null else ""
	var title_l: Label = UITheme.label(
		(raw_t if raw_t != "" else sid) if visited else "尚未踏足的章节",
		"text_primary" if visited else "text_muted", "font_size_base", true, "title")
	title_l.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	vb.add_child(title_l)

	if not visited:
		var fog_l: Label = UITheme.label("推进主线或改命分支后解锁此幕详情", "text_muted", "font_size_hud")
		fog_l.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		vb.add_child(fog_l)
		return card

	var loc_id: String = str(sc.get("location_id", "")) if sc.get("location_id") != null else ""
	var loc_name: String = str(locs.get(loc_id, {}).get("display_name", "")) if locs.has(loc_id) else ""
	var meta_p: PackedStringArray = PackedStringArray()
	if loc_name != "":
		meta_p.append(loc_name)
	var tod_s: String = str(TIME_LABELS.get(str(sc.get("time_of_day", "")), ""))
	if tod_s != "":
		meta_p.append(tod_s)
	var wea_s: String = str(WEATHER_LABELS.get(str(sc.get("weather", "")), ""))
	if wea_s != "":
		meta_p.append(wea_s)
	if not meta_p.is_empty():
		vb.add_child(UITheme.label(" · ".join(meta_p), "text_muted", "font_size_hud"))

	var blocks: Array = sc.get("blocks", [])
	for bi in range(blocks.size()):
		var b: Variant = blocks[bi]
		if typeof(b) != TYPE_DICTIONARY or str(b.get("type", "")) != "choice":
			continue
		var c_box: UIPanel = UIPanel.new("inset")
		var cv: VBoxContainer = VBoxContainer.new()
		cv.add_theme_constant_override("separation", UITheme.space(1))
		c_box.add_child(cv)

		var ch_head: HBoxContainer = HBoxContainer.new()
		var ch_lbl: Label = UITheme.label("命运分岔", "accent", "font_size_hud", true)
		ch_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		ch_head.add_child(ch_lbl)
		var cp_key: String = "choice:%s:%d" % [sid, bi]
		if not tracker.get_checkpoint(cp_key).is_empty():
			var jb: UIButton = UIButton.new("跳至抉择", "ghost", "rotate-ccw")
			jb.font_key = "font_size_hud"
			jb.pressed.connect(func() -> void:
				close()
				checkpoint_jump_requested.emit(cp_key)
			)
			ch_head.add_child(jb)
		cv.add_child(ch_head)

		for opt in b.get("options", []):
			if typeof(opt) != TYPE_DICTIONARY:
				continue
			var oid: String = str(opt.get("id", ""))
			var picked: bool = (oid != "" and tracker.chosen_options.has(oid))
			var is_canon: bool = (str(opt.get("lineage", "")) == "canon")
			var ol: Label
			if picked:
				var full_txt: String = str(opt.get("text", ""))
				ol = UITheme.label("✓ " + full_txt.substr(0, 18) + ("…" if full_txt.length() > 18 else ""),
					"accent" if is_canon else "info", "font_size_hud")
			else:
				ol = UITheme.label("待探索 · " + ("原著轨迹" if is_canon else "IF 改命线"), "text_muted", "font_size_hud")
			cv.add_child(ol)
		vb.add_child(c_box)

	var act_row: HBoxContainer = HBoxContainer.new()
	act_row.alignment = BoxContainer.ALIGNMENT_END
	var play_b: UIButton = UIButton.new("从本幕重演", "primary" if is_current else "secondary", "play")
	play_b.font_key = "font_size_hud"
	play_b.pressed.connect(func() -> void:
		close()
		scene_jump_requested.emit(sid)
	)
	act_row.add_child(play_b)
	vb.add_child(act_row)
	return card


func _layout_and_connect(
	col_cards: Array, cards_by_sid: Dictionary, edge_meta: Array,
	tracker: RefCounted, curr_sid: String
) -> void:
	if not is_inside_tree():
		return
	var col_heights: Array[float] = []
	var max_col_h: float = 360.0
	for c_list in col_cards:
		var h_sum: float = 0.0
		for item in c_list:
			var card: PanelContainer = item["card"]
			var sz: Vector2 = card.get_combined_minimum_size()
			card.size = Vector2(CARD_W, sz.y)
			h_sum += sz.y
		if (c_list as Array).size() > 1:
			h_sum += ROW_GAP * float((c_list as Array).size() - 1)
		col_heights.append(h_sum)
		max_col_h = maxf(max_col_h, h_sum)

	var total_w: float = PAD_X * 2.0 + float(col_cards.size()) * CARD_W + float(maxi(0, col_cards.size() - 1)) * COL_GAP
	var total_h: float = max_col_h + PAD_Y * 2.0
	_canvas.custom_minimum_size = Vector2(total_w, total_h)
	_canvas.size = Vector2(total_w, total_h)

	var focus_x: float = 0.0
	for ci in range(col_cards.size()):
		var cx: float = PAD_X + float(ci) * (CARD_W + COL_GAP)
		var cy: float = PAD_Y + (max_col_h - col_heights[ci]) * 0.5
		for item in col_cards[ci]:
			var card2: PanelContainer = item["card"]
			card2.position = Vector2(cx, cy)
			if str(item["sid"]) == curr_sid:
				focus_x = cx
			cy += card2.size.y + ROW_GAP

	_canvas.edges.clear()
	for em in edge_meta:
		var s_from: String = str(em["from"])
		var s_to: String = str(em["to"])
		if not cards_by_sid.has(s_from) or not cards_by_sid.has(s_to):
			continue
		var cf: PanelContainer = cards_by_sid[s_from]
		var ct: PanelContainer = cards_by_sid[s_to]
		var p_from: Vector2 = Vector2(cf.position.x + cf.size.x, cf.position.y + cf.size.y * 0.5)
		var p_to: Vector2 = Vector2(ct.position.x, ct.position.y + ct.size.y * 0.5)
		var both_vis: bool = tracker.visited_scenes.has(s_from) and tracker.visited_scenes.has(s_to)
		_canvas.edges.append({
			"from": p_from,
			"to": p_to,
			"unlocked": both_vis,
			"is_if": bool(em.get("is_if", false)),
		})
	_canvas.queue_redraw()
	if focus_x > 380.0:
		_scroll.scroll_horizontal = maxi(0, int(focus_x - 240.0))
