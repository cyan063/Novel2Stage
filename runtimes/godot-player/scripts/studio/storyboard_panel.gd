class_name StoryboardPanel
extends VBoxContainer
## 步骤 ③：分镜审校与独立导出（三栏：场次卡片 / 逐句台本流 / 7 槽位站位快照 + 单句导演快修）。
##
## 兼容：保留 scenes_list / segments_list 的 select(i) 与 item_count，以及 _on_scene_idx_selected /
## _on_segment_idx_selected，供冒烟测试与截图脚本使用。

signal scene_selected(scene_id: String)
signal segment_selected(scene_id: String, segment_id: String)
signal override_submitted(payload: Dictionary)
signal exploration_requested(candidate: Dictionary, characters: Array)
signal overrides_batch_submitted(payloads: Array)
signal rebuild_scene_requested(scene_id: String)
signal generate_chapter_requested(index: int, regenerate: bool)
signal select_chapters_requested
signal play_full_requested()
signal play_scene_requested(scene_id: String)
signal slot_portrait_requested(character_id: String, expression: String, variant: String)
signal outfits_requested(character: String, variant: String, anchor: String)
signal inbox_action_requested(item_id: String, action: String, item: Dictionary)

const STAGE_SLOTS: Array[String] = ["L3", "L2", "L1", "M", "R1", "R2", "R3"]
const LoadingView = preload("res://scripts/ui/ui_workshop_loading.gd")
const FxLibrary = preload("res://scripts/workshop/fx_library.gd")

var dag_lbl: Label
var rebuild_sc_btn: UIButton
var play_scene_btn: UIButton
var play_btn: UIButton
var chapter_picker: OptionButton
var generate_chapter_btn: UIButton
var select_chapters_btn: UIButton
var _exploration_button: UIButton
var _exploration_details: VBoxContainer
var _exploration_picker: OptionButton
var _exploration_context: Label
var _exploration_edit: UIButton

var scenes_list: Object
var segments_list: Object
var scene_title_edit: LineEdit

var slot_boxes: Dictionary = {}
var slot_labels: Dictionary = {}
var slot_sprites: Dictionary = {}
var _slot_char_expr: Dictionary = {}
var _portrait_cache: Dictionary = {}
var _inbox_panel: UIPanel
var _review_picker: OptionButton
var _review_done: UIButton
var _review_items: Array[Dictionary] = []
var _review_segments: Dictionary = {}
var _review_cursor := 0
var _columns_scroll: ScrollContainer
var _busy: bool = false
var seg_preview_lbl: Label
var speaker_opt: OptionButton
var expr_opt: OptionButton
var action_opt: OptionButton
var apply_seg_btn: UIButton
var _music_line: OptionButton
var _music_opt: OptionButton
var _music_apply: UIButton
var _beat_opt: OptionButton
var _beat_apply: UIButton
var _cg_turns := OptionButton.new()
var _cg_apply := UIButton.new("应用", "secondary", "save")
var _fx_add: UIButton
var _fx_tags: HFlowContainer
var _pending_sentence: int = 0

var _scenes: Array = []
var _all_scenes: Array = []
var _chapters: Array = []
var _chapter_counts: Dictionary = {}
var _chapter_id: String = ""
var _pending_segment_ref: String = ""
var _playable: bool = false
var _characters: Array = []
var _char_ids: Array[String] = []
var _vocab_exprs: Array = ["neutral", "happy", "sad", "angry", "surprised", "serious", "thinking"]
var _vocab_actions: Array = ["none", "nod", "shake_head", "step_forward", "step_back", "turn_away", "bow"]

var _cur_scene_id: String = ""
var _cur_start_para: String = ""
var _segments: Array = []
var _cur_seg_id: String = ""
var _scene_box: VBoxContainer
var _scene_buttons: Array[Button] = []
var _seg_box: VBoxContainer
var _seg_buttons: Array[Button] = []
var _cur_scene_idx: int = -1
var _cur_seg_idx: int = -1
var _dag_chip: UIChip
var _inputs: Array[Control] = []
var _slot_state: Dictionary = {}
var _content: VBoxContainer
var _load_view: LoadingView


class _ListFacade extends RefCounted:
	var _owner: Object
	var _kind: String
	var item_count: int:
		get:
			return (_owner.get("_scenes") as Array).size() if _kind == "scenes" else (_owner.get("_segments") as Array).size()

	func _init(owner: Object, kind: String) -> void:
		_owner = owner
		_kind = kind

	func select(index: int) -> void:
		_owner.call("_mark_scene" if _kind == "scenes" else "_mark_segment", index)

	func clear() -> void:
		pass


func _init() -> void:
	size_flags_horizontal = Control.SIZE_EXPAND_FILL
	size_flags_vertical = Control.SIZE_EXPAND_FILL
	add_theme_constant_override("separation", UITheme.space(3))
	add_to_group(UITheme.GROUP)
	scenes_list = _ListFacade.new(self, "scenes")
	segments_list = _ListFacade.new(self, "segments")
	_build_ui()
	set_busy(false)


func _build_ui() -> void:
	_content = VBoxContainer.new()
	_content.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_content.add_theme_constant_override("separation", UITheme.space(3))
	add_child(_content)
	_load_view = LoadingView.new("clapperboard", LoadingView.Layout.STAGE)
	add_child(_load_view)

	var top_bar := HFlowContainer.new()
	top_bar.add_theme_constant_override("h_separation", UITheme.space(3))
	top_bar.add_theme_constant_override("v_separation", UITheme.space(2))
	_dag_chip = UIChip.new("等待生成", "neutral", "git-branch")
	_dag_chip.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	top_bar.add_child(_dag_chip)
	dag_lbl = UITheme.label("完成章节生成后可在此逐幕审校站位、快修说话人或一键导出作品。", "text_muted", "font_size_hud")
	dag_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	dag_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	dag_lbl.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	top_bar.add_child(dag_lbl)

	rebuild_sc_btn = UIButton.new("仅重跑本幕", "ghost", "refresh-cw")
	rebuild_sc_btn.disabled = true
	rebuild_sc_btn.pressed.connect(func() -> void:
		if _cur_scene_id != "":
			rebuild_scene_requested.emit(_cur_scene_id)
	)
	top_bar.add_child(rebuild_sc_btn)
	play_scene_btn = UIButton.new("试玩本幕", "secondary", "play")
	play_scene_btn.disabled = true
	play_scene_btn.pressed.connect(func() -> void:
		if _cur_scene_id != "":
			play_scene_requested.emit(_cur_scene_id)
	)
	top_bar.add_child(play_scene_btn)
	play_btn = UIButton.new("完整试玩", "secondary", "clapperboard")
	play_btn.disabled = true
	play_btn.pressed.connect(func() -> void: play_full_requested.emit())
	top_bar.add_child(play_btn)
	_content.add_child(top_bar)

	var chapter_bar := HFlowContainer.new()
	chapter_bar.add_theme_constant_override("h_separation", UITheme.space(3))
	chapter_bar.add_theme_constant_override("v_separation", UITheme.space(2))
	_content.add_child(chapter_bar)
	chapter_bar.add_child(UITheme.label("章节", "text_primary", "font_size_hud"))
	chapter_picker = OptionButton.new()
	chapter_picker.fit_to_longest_item = false
	chapter_picker.clip_text = true
	chapter_picker.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	chapter_picker.custom_minimum_size.x = UITheme.px(220)
	chapter_picker.item_selected.connect(func(index: int) -> void:
		_pending_segment_ref = ""
		_chapter_id = str(chapter_picker.get_item_metadata(index))
		_apply_chapter_filter()
	)
	chapter_bar.add_child(chapter_picker)
	generate_chapter_btn = UIButton.new("生成本章", "primary", "wand-2")
	generate_chapter_btn.pressed.connect(func() -> void:
		for chapter in _chapters:
			if str(chapter.get("id", "")) == _chapter_id:
				generate_chapter_requested.emit(int(chapter["index"]), int(_chapter_counts.get(_chapter_id, 0)) > 0)
				return
	)
	chapter_bar.add_child(generate_chapter_btn)
	select_chapters_btn = UIButton.new("多选章节", "secondary", "list-checks")
	select_chapters_btn.pressed.connect(func() -> void: select_chapters_requested.emit())
	chapter_bar.add_child(select_chapters_btn)
	_exploration_button = UIButton.new("地图入口候选", "secondary")
	_exploration_button.hide()
	_exploration_button.pressed.connect(func() -> void:
		_exploration_details.visible = not _exploration_details.visible
	)
	chapter_bar.add_child(_exploration_button)
	_exploration_details = VBoxContainer.new()
	_exploration_details.hide()
	_content.add_child(_exploration_details)
	_exploration_picker = OptionButton.new()
	_exploration_picker.fit_to_longest_item = false
	_exploration_picker.item_selected.connect(_show_exploration_candidate)
	_exploration_details.add_child(_exploration_picker)
	_exploration_context = UITheme.label("", "text_muted", "font_size_hud")
	_exploration_context.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_exploration_details.add_child(_exploration_context)
	_exploration_edit = UIButton.new("配置地图对话", "secondary", "map")
	_exploration_edit.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
	_exploration_edit.pressed.connect(func() -> void:
		var candidate: Dictionary = _exploration_picker.get_selected_metadata()
		if candidate.get("can_insert", false):
			var context := candidate.duplicate()
			context["earlier_visits"] = _earlier_visits(candidate["after_segment_id"])
			exploration_requested.emit(context, _characters)
		else:
			override_submitted.emit({
				"op": "split_scene", "anchor": {"paragraph": candidate["next_paragraph_id"]},
			})
	)
	_exploration_details.add_child(_exploration_edit)

	_inbox_panel = UIPanel.new("inset", {"pad_h": float(UITheme.space(3)), "pad_v": float(UITheme.space(2))})
	_inbox_panel.visible = false
	var reviews := HBoxContainer.new()
	_inbox_panel.add_child(reviews)
	_review_picker = OptionButton.new()
	_review_picker.fit_to_longest_item = false
	_review_picker.clip_text = true
	_review_picker.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_review_picker.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_review_picker.item_selected.connect(_show_review)
	reviews.add_child(_review_picker)
	for step in [-1, 1]:
		var nav := UIButton.new("上一处" if step < 0 else "下一处", "ghost")
		nav.font_key = "font_size_hud"
		nav.pressed.connect(func() -> void:
			var current := _review_picker.selected
			var index: int = current + step if current >= 0 else _review_cursor + mini(step, 0)
			_show_review(wrapi(index, 0, _review_items.size()))
		)
		reviews.add_child(nav)
	_review_done = UIButton.new("已核对", "secondary")
	_review_done.font_key = "font_size_hud"
	_review_done.tooltip_text = "只标记当前项已核对。修改台词后请点「应用修正并增量刷新」。"
	_review_done.pressed.connect(func() -> void:
		var item := _review_items[_review_picker.selected]
		inbox_action_requested.emit(str(item.id), "dismiss", item)
	)
	reviews.add_child(_review_done)
	_content.add_child(_inbox_panel)

	var columns_scroll := ScrollContainer.new()
	_columns_scroll = columns_scroll
	columns_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	columns_scroll.custom_minimum_size.y = UITheme.px(140)
	columns_scroll.follow_focus = true
	_content.add_child(columns_scroll)
	var main_h := BoxContainer.new()
	main_h.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	main_h.size_flags_vertical = Control.SIZE_EXPAND_FILL
	main_h.add_theme_constant_override("separation", UITheme.space(3))
	columns_scroll.add_child(main_h)

	# ---------------- 左：场次 ----------------
	var left_card: UIPanel = UIPanel.new("card", {"pad_h": float(UITheme.space(3)), "pad_v": float(UITheme.space(3))})
	left_card.custom_minimum_size = Vector2(UITheme.px(270), 0)
	main_h.add_child(left_card)
	var left_v: VBoxContainer = VBoxContainer.new()
	left_v.add_theme_constant_override("separation", UITheme.space(2))
	left_card.add_child(left_v)
	left_v.add_child(UITheme.label("场次", "text_primary", "font_size_base", true, "title"))
	var sc_scroll: ScrollContainer = ScrollContainer.new()
	sc_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	sc_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	left_v.add_child(sc_scroll)
	_scene_box = VBoxContainer.new()
	_scene_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_scene_box.add_theme_constant_override("separation", UITheme.space(1))
	sc_scroll.add_child(_scene_box)

	var st_row: HBoxContainer = HBoxContainer.new()
	st_row.add_theme_constant_override("separation", UITheme.space(2))
	scene_title_edit = UIField.line("选中幕标题…")
	st_row.add_child(scene_title_edit)
	var st_btn: UIButton = UIButton.new("改名", "secondary")
	st_btn.pressed.connect(_on_save_scene_title)
	st_row.add_child(st_btn)
	left_v.add_child(st_row)

	# ---------------- 中：台本流 ----------------
	var mid_card: UIPanel = UIPanel.new("card", {"pad_h": float(UITheme.space(3)), "pad_v": float(UITheme.space(3))})
	mid_card.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	mid_card.custom_minimum_size = Vector2(UITheme.px(380), 0)
	main_h.add_child(mid_card)
	var mid_v: VBoxContainer = VBoxContainer.new()
	mid_v.add_theme_constant_override("separation", UITheme.space(2))
	mid_card.add_child(mid_v)
	mid_v.add_child(UITheme.label("本幕台本流", "text_primary", "font_size_base", true, "title"))
	mid_v.add_child(UITheme.label("点选任意一句，在右侧预览站位并快修。", "text_muted", "font_size_hud"))
	var seg_scroll: ScrollContainer = ScrollContainer.new()
	seg_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	seg_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	mid_v.add_child(seg_scroll)
	_seg_box = VBoxContainer.new()
	_seg_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_seg_box.add_theme_constant_override("separation", UITheme.space(1))
	seg_scroll.add_child(_seg_box)

	# ---------------- 右：站位 + 快修 ----------------
	var right_card: UIPanel = UIPanel.new("card", {"pad_h": float(UITheme.space(4)), "pad_v": float(UITheme.space(3))})
	right_card.custom_minimum_size = Vector2(UITheme.px(400), 0)
	main_h.add_child(right_card)
	var rscroll: ScrollContainer = ScrollContainer.new()
	rscroll.follow_focus = true
	right_card.add_child(rscroll)
	var fit_columns := func() -> void:
		var width := minf(columns_scroll.size.x, get_viewport_rect().size.x)
		var stacked: bool = width < UITheme.px(1090)
		main_h.custom_maximum_size.x = width if stacked else -1.0
		main_h.vertical = stacked
		left_card.custom_minimum_size.x = 0 if stacked else UITheme.px(270)
		mid_card.custom_minimum_size.x = 0 if stacked else UITheme.px(380)
		right_card.custom_minimum_size.x = 0 if stacked else UITheme.px(400)
		sc_scroll.custom_minimum_size.y = UITheme.px(132) if stacked else 0
		seg_scroll.custom_minimum_size.y = UITheme.px(160) if stacked else 0
		rscroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED if stacked else ScrollContainer.SCROLL_MODE_AUTO
	columns_scroll.resized.connect(fit_columns)
	ready.connect(func() -> void: get_viewport().size_changed.connect(fit_columns), CONNECT_ONE_SHOT)
	var rv: VBoxContainer = VBoxContainer.new()
	rv.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	rv.add_theme_constant_override("separation", UITheme.space(3))
	rscroll.add_child(rv)

	rv.add_child(UITheme.label("7 槽位舞台站位", "text_primary", "font_size_base", true, "title"))
	var slots_grid := HFlowContainer.new()
	slots_grid.add_theme_constant_override("h_separation", UITheme.space(1))
	slots_grid.add_theme_constant_override("v_separation", UITheme.space(1))
	rv.add_child(slots_grid)
	for sl in STAGE_SLOTS:
		var box: UIPanel = UIPanel.new("inset", func() -> Dictionary: return _slot_style(sl))
		box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		box.custom_minimum_size = Vector2(UITheme.px(46), UITheme.px(118))
		var sv: VBoxContainer = VBoxContainer.new()
		sv.alignment = BoxContainer.ALIGNMENT_CENTER
		sv.add_theme_constant_override("separation", 2)
		box.add_child(sv)
		var code_l: Label = UITheme.label(sl, "text_muted", "font_size_hud")
		code_l.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		sv.add_child(code_l)
		var spr_rect: TextureRect = TextureRect.new()
		spr_rect.custom_minimum_size = Vector2(UITheme.px(36), UITheme.px(54))
		spr_rect.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		spr_rect.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
		spr_rect.visible = false
		sv.add_child(spr_rect)
		var occ_l: Label = UITheme.label("—", "text_muted", "font_size_hud")
		occ_l.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		occ_l.autowrap_mode = TextServer.AUTOWRAP_ARBITRARY
		sv.add_child(occ_l)
		var change := Button.new()
		change.flat = true
		change.name = "ChangeOutfit"
		change.hide()
		change.pressed.connect(func() -> void:
			if _slot_char_expr.has(sl) and _cur_scene_idx >= 0:
				var parts := str(_slot_char_expr[sl]).split("/")
				outfits_requested.emit(parts[0], parts[1], str(_scenes[_cur_scene_idx].get("start_paragraph", "")))
		)
		box.add_child(change)
		slots_grid.add_child(box)
		slot_boxes[sl] = box
		slot_labels[sl] = occ_l
		slot_sprites[sl] = spr_rect
		_slot_state[sl] = {"active": false, "focused": false}

	rv.add_child(UITheme.label("单句导演快修", "accent", "font_size_base", true))
	rv.add_child(UITheme.label("修改后会秒级增量重建 StoryPackage。", "text_muted", "font_size_hud"))

	var prev_box: UIPanel = UIPanel.new("inset", {"pad_h": float(UITheme.space(4)), "pad_v": float(UITheme.space(3)), "bw_left": 3,
		"border": UITheme.col("accent", 0.6)})
	seg_preview_lbl = UITheme.label("在中间列表点选一句台词即可预览与修正。", "text_primary", "font_size_base")
	seg_preview_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	prev_box.add_child(seg_preview_lbl)
	rv.add_child(prev_box)

	speaker_opt = OptionButton.new()
	speaker_opt.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	expr_opt = OptionButton.new()
	expr_opt.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	action_opt = OptionButton.new()
	action_opt.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	for option in [speaker_opt, expr_opt, action_opt]:
		option.fit_to_longest_item = false
		option.clip_text = true
		option.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	rv.add_child(UIField.new("说话人归属", speaker_opt))
	var ea_row: HBoxContainer = HBoxContainer.new()
	ea_row.add_theme_constant_override("separation", UITheme.space(3))
	ea_row.add_child(UIField.new("神态表情", expr_opt))
	ea_row.add_child(UIField.new("舞台动作", action_opt))
	rv.add_child(ea_row)

	apply_seg_btn = UIButton.new("应用修正并增量刷新", "primary", "save")
	apply_seg_btn.disabled = true
	apply_seg_btn.pressed.connect(_on_apply_segment_fix)
	rv.add_child(apply_seg_btn)

	_music_line = OptionButton.new()
	_music_line.fit_to_longest_item = false
	_music_line.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_music_line.clip_text = true
	_music_line.item_selected.connect(func(index: int) -> void:
		_pending_sentence = index
		_select_line_cues()
	)
	rv.add_child(_music_line)
	_beat_opt = OptionButton.new()
	_beat_opt.fit_to_longest_item = false
	_beat_opt.clip_text = true
	_beat_opt.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	for item in [["自动编排", "auto"], ["常规呈现", "normal"], ["单独呈现", "accent"], ["看受话人的反应", "listener"], ["全屏旁白", "center"]]:
		_beat_opt.add_item(item[0])
		_beat_opt.set_item_metadata(_beat_opt.item_count - 1, item[1])
	var beat_row := HBoxContainer.new()
	_beat_opt.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	beat_row.add_child(_beat_opt)
	_beat_apply = UIButton.new("应用", "secondary", "save")
	_beat_apply.pressed.connect(_apply_scene_beat)
	beat_row.add_child(_beat_apply)
	rv.add_child(UIField.new("此句的演出", beat_row))
	var cg_row := HBoxContainer.new()
	_cg_turns.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_cg_turns.add_item("无 CG")
	for turns in range(1, 7):
		_cg_turns.add_item("持续 %d 条对白" % turns)
	_cg_turns.tooltip_text = "从片段开头显示。连续旁白有时长上限，换场或新 CG 会提前结束。"
	cg_row.add_child(_cg_turns)
	cg_row.add_child(_cg_apply)
	_cg_apply.pressed.connect(func() -> void:
		_pending_segment_ref = _cur_seg_id
		override_submitted.emit({"op":"set_event_cg", "anchor":{"segment":_cur_seg_id}, "value":{"turns":_cg_turns.selected}})
	)
	rv.add_child(UIField.new("此片段开始的剧情 CG", cg_row))
	_music_opt = OptionButton.new()
	_music_opt.fit_to_longest_item = false
	rv.add_child(UIField.new("此句开始的配乐", _music_opt))
	_music_apply = UIButton.new("应用配乐", "secondary", "music")
	_music_apply.pressed.connect(_apply_music_cue)
	rv.add_child(_music_apply)
	_fx_add = UIButton.new("为此片段插入特效", "secondary", "sparkles")
	_fx_add.disabled = true
	_fx_add.pressed.connect(_open_fx)
	rv.add_child(_fx_add)
	_fx_tags = HFlowContainer.new()
	rv.add_child(_fx_tags)

	_inputs = [scene_title_edit, speaker_opt, expr_opt, action_opt, _music_line, _music_opt, _beat_opt]
	refresh_theme()


func _slot_style(slot: String) -> Dictionary:
	var st: Dictionary = _slot_state.get(slot, {})
	if bool(st.get("focused", false)):
		return {"bg": UITheme.col("accent", 0.22), "border": UITheme.col("accent"), "border_width": 2.0, "pad_h": 4.0, "pad_v": 6.0}
	if bool(st.get("active", false)):
		return {"bg": UITheme.col("info", 0.14), "border": UITheme.col("info", 0.8), "border_width": 1.0, "pad_h": 4.0, "pad_v": 6.0}
	return {"bg": UITheme.col("bg_primary", 0.5), "pad_h": 4.0, "pad_v": 6.0}


func refresh_theme() -> void:
	for ctrl in _inputs:
		if ctrl != null:
			UIInputStyle.apply(ctrl)
	_style_scene_cards()
	_style_seg_cards()


func _mark_scene(index: int) -> void:
	_cur_scene_idx = index
	_style_scene_cards()


func _mark_segment(index: int) -> void:
	_cur_seg_idx = index
	_style_seg_cards()


func _card_style(btn: Button, selected: bool, bar_color: Color) -> void:
	var base: Dictionary = {"bg": UITheme.col("accent", 0.14) if selected else UITheme.col("bg_primary", 0.0),
		"border": bar_color, "border_width": 0.0, "bw_left": 4 if selected else 3,
		"pad_h": 0.0, "pad_v": 0.0}
	var hover: Dictionary = base.duplicate()
	if not selected:
		hover["bg"] = UITheme.col("text_primary", 0.06)
	btn.add_theme_stylebox_override("normal", UITheme.style_with("panel.plain", base))
	btn.add_theme_stylebox_override("hover", UITheme.style_with("panel.plain", hover))
	btn.add_theme_stylebox_override("pressed", UITheme.style_with("panel.plain", hover))
	btn.add_theme_stylebox_override("focus", UITheme.style("focus"))


func _style_scene_cards() -> void:
	for i in range(_scene_buttons.size()):
		_card_style(_scene_buttons[i], i == _cur_scene_idx, UITheme.col("accent") if i == _cur_scene_idx else UITheme.col("border"))


func _style_seg_cards() -> void:
	for i in range(_seg_buttons.size()):
		var btn: Button = _seg_buttons[i]
		_card_style(btn, i == _cur_seg_idx, btn.get_meta("bar", UITheme.col("border")))


func _speaker_color(spk: String) -> Color:
	if spk == "":
		return UITheme.col("text_muted", 0.5)
	var h: int = 0
	for ch in spk:
		h = (h * 31 + ch.unicode_at(0)) % 360
	return Color.from_hsv(float(h) / 360.0, 0.5, 0.82 if not UITheme.is_light else 0.55)


func set_characters_catalog(chars: Array) -> void:
	_characters = chars
	_rebuild_dropdowns()


func begin_loading() -> void:
	set_load_message("正在加载演出…", true)


func set_load_message(message: String, loading: bool = false) -> void:
	_load_view.set_message(message, loading)
	_content.visible = message.is_empty()


func set_scenes_overview(resp: Dictionary, playable: bool, focus_index: Variant = null) -> void:
	_all_scenes = resp.get("scenes", []) if typeof(resp.get("scenes")) == TYPE_ARRAY else []
	_chapters = resp.get("chapters", []) if typeof(resp.get("chapters")) == TYPE_ARRAY else []
	_playable = playable
	var vocab: Dictionary = resp.get("vocab", {}) if typeof(resp.get("vocab")) == TYPE_DICTIONARY else {}
	if typeof(vocab.get("expressions")) == TYPE_ARRAY and not (vocab["expressions"] as Array).is_empty():
		_vocab_exprs = vocab["expressions"]
	if typeof(vocab.get("actions")) == TYPE_ARRAY and not (vocab["actions"] as Array).is_empty():
		_vocab_actions = vocab["actions"]
	_rebuild_dropdowns()
	_music_opt.clear()
	_music_opt.add_item("沿用当前配乐")
	_music_opt.set_item_metadata(0, {"action": "keep"})
	_music_opt.add_item("停止配乐")
	_music_opt.set_item_metadata(1, {"action": "stop"})
	for tag in vocab.get("music_tags", []):
		if tag != "silence":
			_music_opt.add_item(str(tag))
			_music_opt.set_item_metadata(_music_opt.item_count - 1, {"action": "play", "tag": tag})

	var dag: Variant = resp.get("dag_diagnostics")
	if typeof(dag) == TYPE_DICTIONARY:
		var ok: bool = bool(dag.get("ok", true))
		var terms: int = int(dag.get("terminal_paths_count", 1))
		var deads: int = int(dag.get("dead_ends_count", 0))
		var unreach: Array = dag.get("unreachable_scenes", []) if typeof(dag.get("unreachable_scenes")) == TYPE_ARRAY else []
		if ok:
			_dag_chip.text = "分支健康"
			_dag_chip.tone = "success"
			_dag_chip.set_icon("check-circle")
			dag_lbl.text = "作品共 %d 幕 · 可达结局路径 %d 条" % [_all_scenes.size(), terms]
		else:
			_dag_chip.text = "分支警告"
			_dag_chip.tone = "danger"
			_dag_chip.set_icon("alert-triangle")
			dag_lbl.text = "检测到 %d 处死胡同 / %d 幕不可达场景" % [deads, unreach.size()]
	else:
		_dag_chip.text = "等待生成"
		_dag_chip.tone = "neutral"
		_dag_chip.set_icon("git-branch")
		dag_lbl.text = "选择章节生成分镜与剧本。"
	if focus_index is int:
		_select_chapter_id(focus_index)
	_rebuild_chapter_picker()
	_apply_chapter_filter()
	if _cur_scene_id.is_empty():
		set_load_message("")


func reset_project() -> void:
	_chapter_id = ""
	_cur_scene_id = ""
	_pending_segment_ref = ""
	invalidate_portrait_previews()
	set_stage_inbox([])
	set_characters_catalog([])
	set_scenes_overview({}, false)


func invalidate_portrait_previews() -> void:
	_portrait_cache.clear()


func _rebuild_chapter_picker() -> void:
	_chapter_counts.clear()
	for scene in _all_scenes:
		var chapter_id: String = str(scene.get("chapter_id", ""))
		_chapter_counts[chapter_id] = int(_chapter_counts.get(chapter_id, 0)) + 1
	chapter_picker.clear()
	chapter_picker.add_item("全部已生成章节")
	chapter_picker.set_item_metadata(0, "")
	var selected: int = 0
	for chapter in _chapters:
		var id: String = str(chapter["id"])
		var title: String = str(chapter.get("title", ""))
		var count: int = int(_chapter_counts.get(id, 0))
		chapter_picker.add_item("%s · %s" % [title, "%d 幕" % count if count > 0 else "未生成"])
		var index: int = chapter_picker.item_count - 1
		chapter_picker.set_item_metadata(index, id)
		if id == _chapter_id:
			selected = index
	chapter_picker.select(selected)
	_chapter_id = str(chapter_picker.get_item_metadata(selected))


func focus_chapter(chapter_index: int) -> void:
	_select_chapter_id(chapter_index)
	_rebuild_chapter_picker()
	_apply_chapter_filter()


func _select_chapter_id(chapter_index: int) -> void:
	_chapter_id = ""
	for chapter in _chapters:
		if int(chapter["index"]) == chapter_index:
			_chapter_id = str(chapter["id"])
			break


func _apply_chapter_filter(preferred_scene: String = "") -> void:
	if preferred_scene == "":
		preferred_scene = _cur_scene_id
	_scenes = _all_scenes if _chapter_id == "" else _all_scenes.filter(
		func(scene: Dictionary) -> bool: return scene.get("chapter_id") == _chapter_id
	)

	_rebuild_scene_cards()

	if not _scenes.is_empty():
		var pick: int = 0
		for i in range(_scenes.size()):
			if str(_scenes[i].get("scene_id", "")) == preferred_scene:
				pick = i
				break
		_on_scene_idx_selected(pick)
	else:
		_cur_scene_id = ""
		_cur_start_para = ""
		_cur_scene_idx = -1
		_exploration_button.hide()
		_exploration_details.hide()
		scene_title_edit.clear()
		_clear_scene_detail()
	set_busy(_busy)


func _rebuild_scene_cards() -> void:
	for ch in _scene_box.get_children():
		_scene_box.remove_child(ch)
		ch.queue_free()
	_scene_buttons.clear()
	if _scenes.is_empty():
		var title: String = "还没有舞台剧本" if _chapter_id == "" else "本章尚未生成"
		_scene_box.add_child(UIEmptyState.new("clapperboard", title, "从章节下拉框选择一章生成，或点击「多选章节」。"))
		return
	for i in range(_scenes.size()):
		var sc: Dictionary = _scenes[i]
		var idx: int = i
		var btn: Button = Button.new()
		btn.custom_minimum_size = Vector2(0, UITheme.px(62))
		btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		btn.focus_mode = Control.FOCUS_ALL
		btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		btn.pressed.connect(func() -> void:
			_pending_segment_ref = ""
			_on_scene_idx_selected(idx)
		)
		var col: VBoxContainer = VBoxContainer.new()
		col.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
		col.offset_left = UITheme.space(3)
		col.offset_right = -UITheme.space(3)
		col.alignment = BoxContainer.ALIGNMENT_CENTER
		col.add_theme_constant_override("separation", 2)
		col.mouse_filter = Control.MOUSE_FILTER_IGNORE
		btn.add_child(col)
		var sid: String = str(sc.get("scene_id", ""))
		var tl: UILabel = UILabel.new(str(sc.get("title", sid)), "text_primary", "font_size_base", true)
		tl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
		tl.mouse_filter = Control.MOUSE_FILTER_IGNORE
		col.add_child(tl)
		var meta: HBoxContainer = HBoxContainer.new()
		meta.mouse_filter = Control.MOUSE_FILTER_IGNORE
		meta.add_theme_constant_override("separation", UITheme.space(2))
		var cnt: UILabel = UILabel.new("%s · %d 句" % [sid, int(sc.get("segment_count", 0))], "text_muted", "font_size_hud")
		cnt.mouse_filter = Control.MOUSE_FILTER_IGNORE
		meta.add_child(cnt)
		var low_c: int = int(sc.get("low_confidence_count", 0))
		if low_c > 0:
			var chip: UIChip = UIChip.new("%d 处待核" % low_c, "warning", "alert-triangle")
			chip.mouse_filter = Control.MOUSE_FILTER_IGNORE
			meta.add_child(chip)
		if WorkshopPages.EXPLORATION_ENABLED and not (sc.get("exploration_candidates", []) as Array).is_empty():
			var tag := UITheme.label("地图候选", "info", "font_size_hud")
			tag.mouse_filter = Control.MOUSE_FILTER_IGNORE
			meta.add_child(tag)
		col.add_child(meta)
		_scene_box.add_child(btn)
		_scene_buttons.append(btn)
	_style_scene_cards()


func _rebuild_dropdowns() -> void:
	speaker_opt.clear()
	_char_ids.clear()
	speaker_opt.add_item("（无说话人 / 叙事旁白）")
	_char_ids.append("")
	for c in _characters:
		if typeof(c) == TYPE_DICTIONARY:
			var cid: String = str(c.get("id", ""))
			if cid not in ["", "char_unknown", "char_crowd"]:
				speaker_opt.add_item("%s [%s]" % [str(c.get("display_name", cid)), cid])
				_char_ids.append(cid)

	expr_opt.clear()
	for ex in _vocab_exprs:
		expr_opt.add_item(str(ex))

	action_opt.clear()
	if not _vocab_actions.has("none"):
		action_opt.add_item("none")
	for ac in _vocab_actions:
		action_opt.add_item(str(ac))


func _on_scene_idx_selected(idx: int) -> void:
	if idx < 0 or idx >= _scenes.size():
		return
	var sc: Dictionary = _scenes[idx]
	_cur_scene_idx = idx
	_cur_scene_id = str(sc.get("scene_id", ""))
	_review_done.disabled = true
	_cur_start_para = str(sc.get("start_paragraph", ""))
	scene_title_edit.text = str(sc.get("title", ""))
	var candidates: Array = sc.get("exploration_candidates", []) if WorkshopPages.EXPLORATION_ENABLED else []
	_exploration_button.visible = not candidates.is_empty()
	_exploration_details.hide()
	_exploration_picker.clear()
	_exploration_picker.visible = candidates.size() > 1
	for candidate in candidates:
		_exploration_picker.add_item(str(candidate["after_segment_id"]))
		_exploration_picker.set_item_metadata(_exploration_picker.item_count - 1, candidate)
	if not candidates.is_empty():
		_exploration_picker.select(0)
		_show_exploration_candidate(0)
	_clear_scene_detail()
	set_busy(_busy)
	_style_scene_cards()
	scene_selected.emit(_cur_scene_id)


func _earlier_visits(anchor: String) -> Array:
	var earlier: Array = []
	for scene in _all_scenes:
		for window in scene.get("exploration_candidates", []):
			if window["after_segment_id"] == anchor:
				return earlier
			if window.get("can_insert", false):
				for visit in window.get("visits", []):
					earlier.append({
						"id": visit["id"], "scene": scene["title"], "label": visit.get("label", ""),
						"character_id": visit["character_id"], "location_id": visit["location_id"],
					})
	return earlier


func _show_exploration_candidate(index: int) -> void:
	var candidate: Dictionary = _exploration_picker.get_item_metadata(index)
	_exploration_context.text = "%s\n入口前　%s\n接回处　%s\n原文锚点　%s" % [
		candidate["reason"], candidate["before_text"], candidate["after_text"],
		candidate["after_segment_id"],
	]
	if candidate.get("automatic", false):
		_exploration_context.text += "\n章节生成时自动编排，可编辑或移除。"
	var can_insert: bool = candidate.get("can_insert", false)
	_exploration_edit.visible = true
	if not can_insert:
		_exploration_edit.text = "按候选切分场景"
	else:
		_exploration_edit.text = "编辑地图入口" if not candidate.get("visits", []).is_empty() else "配置地图对话"


func _clear_scene_detail() -> void:
	_segments = []
	_cur_seg_id = ""
	_cur_seg_idx = -1
	_fx_add.disabled = true
	_fx_tags.hide()
	seg_preview_lbl.text = ""
	_rebuild_seg_cards()
	set_stage_snapshot({})


func _rebuild_seg_cards() -> void:
	for ch in _seg_box.get_children():
		_seg_box.remove_child(ch)
		ch.queue_free()
	_seg_buttons.clear()
	if _segments.is_empty():
		_seg_box.add_child(UIEmptyState.new("scroll-text", "没有可审校的台词", "选择左侧一幕后，这里会列出逐句台本。"))
		return
	var name_map: Dictionary = {}
	for c in _characters:
		if typeof(c) == TYPE_DICTIONARY:
			name_map[str(c.get("id", ""))] = str(c.get("display_name", ""))

	for i in range(_segments.size()):
		var seg: Variant = _segments[i]
		if typeof(seg) != TYPE_DICTIONARY:
			continue
		var idx: int = i
		var eff: Dictionary = seg.get("effective_value", {}) if typeof(seg.get("effective_value")) == TYPE_DICTIONARY else {}
		var spk: String = str(eff.get("speaker", "")) if eff.get("speaker") != null else ""
		var spk_disp: String = str(name_map.get(spk, spk)) if spk != "" else "旁白"
		var overridden: bool = bool(seg.get("is_overridden", false))
		var bar_col: Color = _speaker_color(spk)

		var btn: Button = Button.new()
		btn.custom_minimum_size = Vector2(0, UITheme.px(54))
		btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		btn.focus_mode = Control.FOCUS_ALL
		btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		btn.set_meta("bar", bar_col)
		btn.pressed.connect(func() -> void:
			UITheme.play_sfx("ui_hover")
			_on_segment_idx_selected(idx)
		)
		var row: HBoxContainer = HBoxContainer.new()
		row.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
		row.offset_left = UITheme.space(3)
		row.offset_right = -UITheme.space(3)
		row.add_theme_constant_override("separation", UITheme.space(3))
		row.mouse_filter = Control.MOUSE_FILTER_IGNORE
		btn.add_child(row)
		var who: UILabel = UILabel.new(spk_disp, "text_muted" if spk == "" else "text_primary", "font_size_hud", true)
		who.custom_minimum_size = Vector2(UITheme.px(64), 0)
		who.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
		who.mouse_filter = Control.MOUSE_FILTER_IGNORE
		row.add_child(who)
		var txt: UILabel = UILabel.new(str(seg.get("text", "")).replace("\n", " "), "text_primary", "font_size_base")
		txt.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		txt.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
		txt.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
		txt.clip_text = true
		txt.mouse_filter = Control.MOUSE_FILTER_IGNORE
		row.add_child(txt)
		if _review_segments.has(seg.get("segment_id")):
			var warning := UITheme.label("待核", "warning", "font_size_hud")
			warning.mouse_filter = Control.MOUSE_FILTER_IGNORE
			row.add_child(warning)
		if overridden:
			var mark: UIIcon = UIIcon.new("pencil", "accent", 14)
			mark.tooltip_text = "已人工修正"
			row.add_child(mark)
		_seg_box.add_child(btn)
		_seg_buttons.append(btn)
	_style_seg_cards()


func set_scene_detail(det: Dictionary) -> void:
	_segments = det.get("segments", []) if typeof(det.get("segments")) == TYPE_ARRAY else []
	_cur_seg_idx = -1
	_rebuild_seg_cards()
	if not _segments.is_empty():
		var pick: int = 0
		if _pending_segment_ref != "":
			for index in range(_segments.size()):
				if str(_segments[index].get("segment_id", "")) == _pending_segment_ref:
					pick = index
					break
		_on_segment_idx_selected(pick)
		_reveal_review()
	else:
		_cur_seg_id = ""
		apply_seg_btn.disabled = true
		_music_apply.disabled = true
		_music_opt.disabled = true
		_beat_apply.disabled = true
		_cg_apply.disabled = true
		_beat_opt.disabled = true
		_fx_add.disabled = true
		_fx_tags.hide()
		_music_line.hide()
		_pending_segment_ref = ""
		_pending_sentence = 0
	set_load_message("")


func _on_segment_idx_selected(idx: int) -> void:
	if idx < 0 or idx >= _segments.size():
		return
	var seg: Dictionary = _segments[idx]
	_cur_seg_idx = idx
	_cur_seg_id = str(seg.get("segment_id", ""))
	_sync_review_selection()
	apply_seg_btn.disabled = _busy or _cur_seg_id == ""
	_style_seg_cards()
	seg_preview_lbl.text = "[%s]  %s" % [_cur_seg_id, str(seg.get("text", "")).substr(0, 96)]
	var sentences: Array = seg.get("sentences", [])
	_music_line.clear()
	for i in range(sentences.size()):
		_music_line.add_item("%d. %s" % [i + 1, str(sentences[i])])
	_music_line.visible = sentences.size() > 1
	var line := _pending_sentence if _pending_segment_ref == _cur_seg_id else 0
	_music_line.select(mini(line, sentences.size() - 1))
	_pending_segment_ref = _cur_seg_id
	_pending_sentence = maxi(0, _music_line.selected)
	_music_line.disabled = _busy
	_music_opt.disabled = _busy
	_music_apply.disabled = _busy
	_beat_opt.disabled = _busy
	_beat_apply.disabled = _busy
	_cg_apply.disabled = _busy
	_cg_turns.select(int(_segments[_cur_seg_idx].get("cg_turns", 0)))
	_fx_add.disabled = _busy
	_show_fx(seg)
	_select_line_cues()

	var eff: Dictionary = seg.get("effective_value", {}) if typeof(seg.get("effective_value")) == TYPE_DICTIONARY else {}
	var spk: String = str(eff.get("speaker", "")) if eff.get("speaker") != null else ""
	var s_pos: int = _char_ids.find(spk)
	if spk == "" and eff.get("block_type") in ["dialogue", "thought"]:
		s_pos = -1
	speaker_opt.select(s_pos)
	if s_pos < 0:
		speaker_opt.text = "多人 · 可改选" if spk == "char_crowd" else "待定 · 请选择说话人"

	var ex: String = str(eff.get("expression", "neutral")) if eff.get("expression") != null else "neutral"
	for i in range(expr_opt.item_count):
		if expr_opt.get_item_text(i) == ex:
			expr_opt.select(i)
			break

	var ac: String = str(eff.get("action", "none")) if eff.get("action") != null else "none"
	for i in range(action_opt.item_count):
		if action_opt.get_item_text(i) == ac:
			action_opt.select(i)
			break

	if _cur_scene_id != "" and _cur_seg_id != "":
		segment_selected.emit(_cur_scene_id, _cur_seg_id)


func set_stage_snapshot(snap: Dictionary) -> void:
	_slot_char_expr.clear()
	for sl in STAGE_SLOTS:
		_slot_state[sl] = {"active": false, "focused": false}
		(slot_labels[sl] as UILabel).text = "—"
		(slot_labels[sl] as UILabel).tooltip_text = ""
		(slot_labels[sl] as UILabel).color_key = "text_muted"
		(slot_labels[sl] as UILabel).refresh_theme()
		slot_boxes[sl].get_node("ChangeOutfit").hide()
		var sr_clear: TextureRect = slot_sprites.get(sl)
		if sr_clear != null:
			sr_clear.texture = null
			sr_clear.visible = false

	var st: Dictionary = snap.get("stage", {}) if typeof(snap.get("stage")) == TYPE_DICTIONARY else {}
	for ch in st.get("on_stage", []):
		if typeof(ch) != TYPE_DICTIONARY:
			continue
		var pos: String = str(ch.get("position", "M"))
		if pos == "center":
			pos = "M"
		if not slot_boxes.has(pos):
			continue
		var foc: bool = bool(ch.get("focused", false))
		var arrow: String = "◀" if str(ch.get("facing", "right")) == "left" else "▶"
		var cid_s: String = str(ch.get("character_id", ""))
		var raw_dn: Variant = ch.get("display_name")
		var nm: String = str(raw_dn) if (raw_dn != null and str(raw_dn) != "") else cid_s
		if nm == cid_s:
			for c_item in _characters:
				if typeof(c_item) == TYPE_DICTIONARY and str(c_item.get("id", "")) == cid_s:
					nm = str(c_item.get("display_name", cid_s))
					break
		var ex: String = str(ch.get("expression", "neutral"))
		if ex == "":
			ex = "neutral"
		_slot_state[pos] = {"active": true, "focused": foc}
		var lbl: UILabel = slot_labels[pos]
		lbl.text = "%s\n%s" % [nm.substr(0, 3), arrow]
		lbl.tooltip_text = "%s %s (%s)" % [nm, arrow, ex]
		lbl.color_key = "accent" if foc else "text_primary"
		lbl.refresh_theme()
		if cid_s != "":
			var vid := str(ch.variant) if ch.get("variant") else "default"
			var change: Button = slot_boxes[pos].get_node("ChangeOutfit")
			change.tooltip_text = "%s · %s · 点击换装" % [nm, ch.get("variant_label", vid)]
			change.accessibility_name = change.tooltip_text
			change.show()
			var ckey: String = "%s/%s/%s" % [cid_s, vid, ex]
			_slot_char_expr[pos] = ckey
			var sr: TextureRect = slot_sprites.get(pos)
			if _portrait_cache.has(ckey) and _portrait_cache[ckey] is Texture2D and sr != null:
				sr.texture = _portrait_cache[ckey]
				sr.visible = true
			else:
				slot_portrait_requested.emit(cid_s, ex, vid)
	for sl in STAGE_SLOTS:
		(slot_boxes[sl] as UIPanel).refresh_theme()


func set_slot_portrait(cid: String, expr: String, tex: Texture2D, variant: String = "default") -> void:
	if tex == null:
		return
	var ckey: String = "%s/%s/%s" % [cid, variant, expr]
	_portrait_cache[ckey] = tex
	for sl in _slot_char_expr.keys():
		if _slot_char_expr[sl] == ckey:
			var sr: TextureRect = slot_sprites.get(sl)
			if sr != null:
				sr.texture = tex
				sr.visible = true


func set_busy(busy: bool) -> void:
	_busy = busy
	chapter_picker.disabled = busy or _chapters.is_empty()
	generate_chapter_btn.disabled = busy or _chapter_id == ""
	generate_chapter_btn.text = "重新生成本章" if int(_chapter_counts.get(_chapter_id, 0)) > 0 else "生成本章"
	select_chapters_btn.disabled = busy or _chapters.is_empty()
	_exploration_button.disabled = busy
	_exploration_edit.disabled = busy or not _playable
	play_btn.disabled = busy or not _playable
	play_scene_btn.disabled = busy or not _playable or _cur_scene_id == ""
	if rebuild_sc_btn != null:
		rebuild_sc_btn.disabled = busy or _cur_scene_id == ""
	if apply_seg_btn != null:
		apply_seg_btn.disabled = busy or _cur_seg_id == ""
	_music_apply.disabled = busy or _cur_seg_id == ""
	_music_opt.disabled = busy or _cur_seg_id == ""
	_music_line.disabled = busy or _cur_seg_id == ""
	_beat_opt.disabled = busy or _cur_seg_id == ""
	_beat_apply.disabled = busy or _cur_seg_id == ""
	_cg_apply.disabled = busy or _cur_seg_id == ""
	_fx_add.disabled = busy or _cur_seg_id == ""
	for tag in _fx_tags.get_children():
		tag.disabled = busy


func _open_fx() -> void:
	if _cur_seg_id.is_empty() or _busy:
		return
	var dialog := FxLibrary.new(true)
	var segment := _cur_seg_id
	get_tree().root.add_child(dialog)
	dialog.insert_requested.connect(func(value: Dictionary) -> void:
		if not _busy and _cur_seg_id == segment:
			override_submitted.emit({"op":"add_effect","anchor":{"segment":segment},"value":value})
	)
	dialog.restore_focus_on_close(_fx_add)
	dialog.closed.connect(dialog.queue_free)
	dialog.open()


func _show_fx(segment: Dictionary) -> void:
	for tag in _fx_tags.get_children():
		_fx_tags.remove_child(tag)
		tag.queue_free()
	var counts := {}
	for cue in segment.get("effects", []):
		var id: String = cue.effect
		var nth: int = counts.get(id,0)
		counts[id] = nth+1
		var button := UIButton.new(EffectManager.CATALOG.get(id,{}).get("label",id), "ghost", "x")
		button.tooltip_text = "移除此片段的「%s」" % button.text
		button.disabled = _busy
		button.pressed.connect(override_submitted.emit.bind({
			"op":"remove_effect", "anchor":{"segment":_cur_seg_id,"effect":id,"nth":nth}
		}))
		_fx_tags.add_child(button)
	_fx_tags.visible = not counts.is_empty()


func jump_to_ref(scene_id_ref: String, seg_id_ref: String) -> void:
	_pending_segment_ref = seg_id_ref
	_pending_sentence = 0
	if scene_id_ref == _cur_scene_id or scene_id_ref.is_empty():
		for j in range(_segments.size()):
			if seg_id_ref.is_empty() or _segments[j].get("segment_id") == seg_id_ref:
				_on_segment_idx_selected(j)
				_reveal_review()
				return
	for i in range(_scenes.size()):
		if _scenes[i].get("scene_id") == scene_id_ref:
			_on_scene_idx_selected(i)
			return
	for scene in _all_scenes:
		if scene.get("scene_id") == scene_id_ref:
			_chapter_id = str(scene.get("chapter_id", ""))
			_rebuild_chapter_picker()
			_apply_chapter_filter(scene_id_ref)
			return


func _reveal_review() -> void:
	if _review_picker.selected < 0 or _review_done.disabled or not is_inside_tree():
		return
	await get_tree().process_frame
	if _cur_scene_idx >= 0 and _cur_scene_idx < _scene_buttons.size():
		(_scene_box.get_parent() as ScrollContainer).ensure_control_visible(_scene_buttons[_cur_scene_idx])
	if _cur_seg_idx >= 0 and _cur_seg_idx < _seg_buttons.size():
		(_seg_box.get_parent() as ScrollContainer).ensure_control_visible(_seg_buttons[_cur_seg_idx])
		_columns_scroll.ensure_control_visible(_seg_buttons[_cur_seg_idx])


func _show_review(index: int) -> void:
	_review_picker.select(index)
	var ref: Dictionary = _review_items[index].ref
	_review_picker.tooltip_text = str(_review_items[index].text)
	jump_to_ref(str(ref.get("scene_id", "")), str(ref.get("segment_id", "")))


func _sync_review_selection() -> void:
	var index := _review_picker.selected
	if index >= 0:
		var ref: Dictionary = _review_items[index].ref
		if ref.get("scene_id", _cur_scene_id) != _cur_scene_id or ref.get("segment_id", _cur_seg_id) != _cur_seg_id:
			index = -1
	if index < 0:
		index = _review_segments.get(_cur_seg_id, -1)
	_review_picker.select(index)
	_review_done.disabled = index < 0
	if index < 0:
		_review_picker.text = "待核对 %d 处 · 选择定位" % _review_items.size()
		_review_picker.tooltip_text = ""
	else:
		_review_cursor = index
		_review_picker.tooltip_text = str(_review_items[index].text)


func set_stage_inbox(items: Array) -> int:
	var selected_id: String = str(_review_items[_review_picker.selected].id) if _review_picker.selected >= 0 else ""
	_review_picker.clear()
	_review_items.clear()
	_review_segments.clear()
	for group in items:
		if group is Dictionary and group.get("type") in ["scene", "speaker", "validation"]:
			for item in group.get("members", [group]):
				var ref: Dictionary = item.get("ref", {})
				if ref.get("scene_id", "") != "" or ref.get("segment_id", "") != "":
					_review_items.append(item)
	_inbox_panel.visible = not _review_items.is_empty()
	if _review_items.is_empty():
		_review_cursor = 0
	_review_items.sort_custom(func(a: Dictionary, b: Dictionary) -> bool:
		var left := str(a.ref.get("scene_id", "")) + "/" + str(a.ref.get("segment_id", ""))
		var right := str(b.ref.get("scene_id", "")) + "/" + str(b.ref.get("segment_id", ""))
		return left.naturalnocasecmp_to(right) < 0 if left != right else str(a.id) < str(b.id)
	)
	var selected := -1
	for i in range(_review_items.size()):
		var item := _review_items[i]
		var ref: Dictionary = item.ref
		var segment := str(ref.get("segment_id", ""))
		if segment != "" and not _review_segments.has(segment):
			_review_segments[segment] = i
		var label := str(item.text).replace("
", " ").left(52)
		_review_picker.add_item("待核 %d/%d · %s · %s" % [i + 1, _review_items.size(), ref.get("scene_id", segment), label])
		_review_picker.set_item_tooltip(i, str(item.text))
		if item.id == selected_id:
			selected = i
	_review_picker.select(selected)
	_sync_review_selection()
	if not _segments.is_empty():
		_rebuild_seg_cards()
	return _review_items.size()


func _select_line_cues() -> void:
	if _cur_seg_idx < 0 or _cur_seg_idx >= _segments.size():
		return
	_select_music_cue()
	var segment: Dictionary = _segments[_cur_seg_idx]
	var line := maxi(0, _music_line.selected)
	var kind := "normal"
	for beat in segment.get("beats", []):
		if int(beat.get("at_sentence", 0)) == line:
			kind = str(beat.get("kind", "normal"))
	var effective: Dictionary = segment.get("effective_value", {})
	var target: String = str(effective.get("target") if effective.get("target") != null else "")
	var can_focus: bool = line == 0 and effective.get("block_type") == "dialogue" and not target.is_empty() and target != effective.get("speaker")
	_beat_opt.set_item_disabled(3, not can_focus)
	_beat_opt.set_item_disabled(4, effective.get("block_type") != "narration" or segment.get("kind") == "quote")
	var manual := false
	for patch in segment.get("overrides", []):
		if patch.get("op") == "set_scene_beat" and not patch.get("orphaned", false):
			var value: Variant = patch.get("value")
			if value is Dictionary and int(value.get("at_sentence", 0)) == line:
				manual = value.get("kind") != "auto"
	var index: int = {"accent": 2, "listener": 3, "center": 4}.get(kind, 1)
	_beat_opt.set_item_text(0, "自动编排" if manual else "自动 · " + _beat_opt.get_item_text(index))
	_beat_opt.select(index if manual else 0)


func _apply_scene_beat() -> void:
	if _cur_seg_id.is_empty() or _beat_opt.selected < 0:
		return
	_pending_segment_ref = _cur_seg_id
	_pending_sentence = maxi(0, _music_line.selected)
	override_submitted.emit({
		"op": "set_scene_beat",
		"anchor": {"segment": _cur_seg_id},
		"value": {"at_sentence": _pending_sentence, "kind": _beat_opt.get_item_metadata(_beat_opt.selected)},
	})


func _select_music_cue() -> void:
	if _cur_seg_idx < 0 or _music_opt.item_count < 2:
		return
	_music_opt.select(0)
	var segment: Dictionary = _segments[_cur_seg_idx]
	for cue in segment.get("music_cues", []):
		if int(cue.get("at_sentence", 0)) != maxi(0, _music_line.selected):
			continue
		if str(cue.get("action", "")) == "stop" or cue.get("tag") == "silence":
			_music_opt.select(1)
			return
		for i in range(2, _music_opt.item_count):
			if _music_opt.get_item_metadata(i).get("tag") == cue.get("tag"):
				_music_opt.select(i)
				return


func _apply_music_cue() -> void:
	if _cur_seg_id.is_empty() or _music_opt.selected < 0:
		return
	var value: Dictionary = _music_opt.get_item_metadata(_music_opt.selected).duplicate()
	value["at_sentence"] = maxi(0, _music_line.selected)
	_pending_segment_ref = _cur_seg_id
	_pending_sentence = value["at_sentence"]
	override_submitted.emit({
		"op": "set_music_cue",
		"anchor": {"segment": _cur_seg_id},
		"value": value,
	})


func _on_apply_segment_fix() -> void:
	if _cur_seg_id == "":
		return
	var batch: Array = []
	var eff: Dictionary = _segments[_cur_seg_idx].get("effective_value", {})
	if speaker_opt.selected > 0:
		batch.append({
			"op": "set_speaker",
			"anchor": {"segment": _cur_seg_id},
			"value": _char_ids[speaker_opt.selected],
		})
	elif speaker_opt.selected == 0 and eff.get("block_type") in ["dialogue", "thought"]:
		batch.append({"op": "set_block_type", "anchor": {"segment": _cur_seg_id}, "value": "narration"})
	if expr_opt.selected >= 0 and expr_opt.get_item_text(expr_opt.selected) != str(eff.get("expression", "neutral")):
		batch.append({
			"op": "set_block_field",
			"anchor": {"segment": _cur_seg_id},
			"field": "expression",
			"value": expr_opt.get_item_text(expr_opt.selected),
		})
	if action_opt.selected >= 0 and action_opt.get_item_text(action_opt.selected) != str(eff.get("action", "none")):
		var act_v: String = action_opt.get_item_text(action_opt.selected)
		batch.append({
			"op": "set_block_field",
			"anchor": {"segment": _cur_seg_id},
			"field": "action",
			"value": act_v,
		})
	if batch.is_empty():
		speaker_opt.grab_focus()
		return
	overrides_batch_submitted.emit(batch)


func _on_save_scene_title() -> void:
	var nt: String = scene_title_edit.text.strip_edges()
	if _cur_start_para == "" or nt == "":
		return
	override_submitted.emit({
		"op": "set_scene_field",
		"anchor": {"scene_start": _cur_start_para},
		"field": "title",
		"value": nt,
	})
