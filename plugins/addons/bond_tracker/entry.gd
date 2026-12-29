extends Node
## L3 参考功能插件：人物羁绊与心意录（演示 StagePluginAPI 事件钩子、HUD/模态挂载与随档持久化）。

var api: RefCounted = null
var modal: ColorRect = null
var list_vbox: VBoxContainer = null
var title_lbl: Label = null
var card_frame: PanelContainer = null
var close_btn: Button = null

var talk_counts: Dictionary = {}
var trust_bonus: int = 0


func register(plugin_api: RefCounted) -> void:
	api = plugin_api
	_build_modal()
	api.mount_overlay(modal)



func on_package_started(pkg: Dictionary) -> void:
	talk_counts.clear()
	trust_bonus = 0
	# 仅当作品包含多角色或分支变量时按需挂载右上角状态徽章
	api.set_status_badge("")


func on_block_presented(_blk: Dictionary, speaker_id: String) -> void:
	if speaker_id == "" or speaker_id in ["char_unknown", "char_crowd", "char_narrator_self"]:
		return
	talk_counts[speaker_id] = int(talk_counts.get(speaker_id, 0)) + 1


var _prev_vars: Dictionary = {}

func on_variables_changed(vars_dict: Dictionary) -> void:
	var old_trust: int = int(_prev_vars.get("trust", 0))
	var new_trust: int = int(vars_dict.get("trust", 0))
	if new_trust != old_trust:
		var diff: int = new_trust - old_trust
		api.spawn_floating_delta("✦ 侠义信任 %s%d" % ["+" if diff > 0 else "", diff])
	if bool(vars_dict.get("revealed_shard", false)) and not bool(_prev_vars.get("revealed_shard", false)):
		api.spawn_floating_delta("✦ 揭晓铁证：【断剑残片】")
	if bool(vars_dict.get("forged_alliance", false)) and not bool(_prev_vars.get("forged_alliance", false)):
		api.spawn_floating_delta("✦ 达成同盟：【生死并肩】")
	_prev_vars = vars_dict.duplicate(true)
	trust_bonus = new_trust * 20
	if bool(vars_dict.get("revealed_shard", false)):
		trust_bonus += 15
	if bool(vars_dict.get("forged_alliance", false)) or bool(vars_dict.get("mod_secret_boat", false)):
		trust_bonus += 25
	_sync_top_badge(vars_dict)

func _sync_top_badge(vars_dict: Dictionary) -> void:
	if vars_dict.is_empty():
		api.set_status_badge("")
		return
	var parts: PackedStringArray = PackedStringArray()
	if vars_dict.has("trust"):
		parts.append("信任  %d" % int(vars_dict.get("trust", 0)))
	if bool(vars_dict.get("forged_alliance", false)) or bool(vars_dict.get("mod_secret_boat", false)):
		parts.append("同盟已成")
	elif bool(vars_dict.get("revealed_shard", false)):
		parts.append("铁证已显")
	api.set_status_badge("  ·  ".join(parts))


func on_save_capture() -> Dictionary:
	return {
		"talk_counts": talk_counts.duplicate(true),
		"trust_bonus": trust_bonus,
	}


func on_save_restore(state: Dictionary) -> void:
	if typeof(state.get("talk_counts")) == TYPE_DICTIONARY:
		talk_counts = (state["talk_counts"] as Dictionary).duplicate(true)
	trust_bonus = int(state.get("trust_bonus", 0))


func _build_modal() -> void:
	var st_cls: Script = api.get_style()
	modal = ColorRect.new()
	modal.visible = false
	modal.color = Color(0.02, 0.03, 0.05, 0.82)
	modal.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

	var cc: CenterContainer = CenterContainer.new()
	cc.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	modal.add_child(cc)

	card_frame = PanelContainer.new()
	card_frame.custom_minimum_size = Vector2(620, 380)
	cc.add_child(card_frame)

	var vb: VBoxContainer = VBoxContainer.new()
	vb.add_theme_constant_override("separation", 14)
	card_frame.add_child(vb)

	var head: HBoxContainer = HBoxContainer.new()
	title_lbl = Label.new()
	title_lbl.text = "♥  江湖同行与心意羁绊录 (L3 Addon)"
	title_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	title_lbl.add_theme_font_size_override("font_size", 20)
	head.add_child(title_lbl)

	close_btn = Button.new()
	close_btn.text = "✕ 关闭"
	close_btn.pressed.connect(func() -> void:
		api.play_ui_sfx("ui_cancel")
		modal.visible = false
	)
	head.add_child(close_btn)
	vb.add_child(head)

	var scroll: ScrollContainer = ScrollContainer.new()
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	vb.add_child(scroll)

	list_vbox = VBoxContainer.new()
	list_vbox.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	list_vbox.add_theme_constant_override("separation", 10)
	scroll.add_child(list_vbox)

	st_cls.call("style_hud_pill", close_btn, false)
	card_frame.add_theme_stylebox_override("panel", st_cls.call(
		"make_stylebox", st_cls.get("COL_PANEL_DEEP"), st_cls.get("COL_GOLD_SOFT"), 12, 1, 2, 1, 1, 24, 18
	))
	title_lbl.add_theme_color_override("font_color", st_cls.get("COL_GOLD"))


func _toggle_modal() -> void:
	modal.visible = not modal.visible
	if modal.visible:
		_refresh_entries()


func _refresh_entries() -> void:
	var st_cls: Script = api.get_style()
	card_frame.add_theme_stylebox_override("panel", st_cls.call(
		"make_stylebox", st_cls.get("COL_PANEL_DEEP"), st_cls.get("COL_GOLD_SOFT"), 12, 1, 2, 1, 1, 24, 18
	))
	title_lbl.add_theme_color_override("font_color", st_cls.get("COL_GOLD"))
	st_cls.call("style_hud_pill", close_btn, false)

	for ch in list_vbox.get_children():
		ch.queue_free()

	var pkg: Dictionary = api.get_package()
	var chars_by_id: Dictionary = pkg.get("characters_by_id", {})
	if talk_counts.is_empty():
		var empty_l: Label = Label.new()
		empty_l.text = "尚未与其他江湖人物展开深入交谈，继续推进剧情即可积累同行羁绊。"
		empty_l.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		empty_l.add_theme_color_override("font_color", st_cls.get("COL_TEXT_SUB"))
		list_vbox.add_child(empty_l)
		return

	for cid in talk_counts.keys():
		var spec: Dictionary = chars_by_id.get(cid, {})
		var cname: String = str(spec.get("display_name", cid))
		var cnt: int = int(talk_counts[cid])
		var score: int = clampi(15 + cnt * 8 + trust_bonus, 0, 100)
		var rank_s: String = "生死同盟" if score >= 80 else ("肝胆相照" if score >= 55 else ("同舟共济" if score >= 30 else "萍水初逢"))

		var row_card: PanelContainer = PanelContainer.new()
		row_card.add_theme_stylebox_override("panel", st_cls.call(
			"make_stylebox", st_cls.get("COL_CARD_BG"), st_cls.get("COL_GOLD_SOFT"), 8, 3, 1, 1, 1, 16, 10
		))
		var rv: VBoxContainer = VBoxContainer.new()
		rv.add_theme_constant_override("separation", 6)
		row_card.add_child(rv)

		var top_r: HBoxContainer = HBoxContainer.new()
		var nl: Label = Label.new()
		nl.text = "%s  ·  【%s】" % [cname, rank_s]
		nl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		nl.add_theme_font_size_override("font_size", 16)
		nl.add_theme_color_override("font_color", st_cls.get("COL_TEXT_MAIN"))
		top_r.add_child(nl)
		var sl: Label = Label.new()
		sl.text = "心意值 %d / 100  （共历交谈 %d 回）" % [score, cnt]
		sl.add_theme_font_size_override("font_size", 13)
		sl.add_theme_color_override("font_color", st_cls.get("COL_GOLD"))
		top_r.add_child(sl)
		rv.add_child(top_r)

		var bar: ProgressBar = ProgressBar.new()
		bar.min_value = 0; bar.max_value = 100; bar.value = score
		bar.show_percentage = false
		bar.custom_minimum_size = Vector2(0, 10)
		rv.add_child(bar)
		list_vbox.add_child(row_card)
