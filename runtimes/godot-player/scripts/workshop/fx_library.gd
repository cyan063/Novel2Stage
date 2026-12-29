extends UIModal
## 素材浏览与演出插入共用同一座独立舞台。

signal insert_requested(value: Dictionary)

const CATALOG = EffectManager.CATALOG
var _stage := StageCanvas.new()
var _search := UIField.line("搜索特效或剧情词")
var _category := OptionButton.new()
var _list := ItemList.new()
var _current := ""
var _repeat: Tween
var _insert: UIButton
var _controls: Dictionary = {}
var _soft := UIToggle.new(UITheme.reduce_motion)
var _info: Label


func _init(editing := false) -> void:
	super(EffectManager.PACK_NAME, "特效预览", "sparkles", Vector2(1080, 738))
	var columns := HBoxContainer.new()
	columns.add_theme_constant_override("separation", UITheme.space(4))
	columns.size_flags_vertical = Control.SIZE_EXPAND_FILL
	body.add_child(columns)
	var left := VBoxContainer.new()
	left.add_theme_constant_override("separation", UITheme.space(2))
	left.custom_minimum_size.x = UITheme.px(212)
	columns.add_child(left)
	_category.add_item("全部分类")
	for group in categories():
		_category.add_item(group)
	left.add_child(_category)
	_search.clear_button_enabled = true
	left.add_child(_search)
	_list.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_list.add_theme_font_override("font", UITheme.font())
	_list.add_theme_font_size_override("font_size", UITheme.fsize("font_size_base"))
	_list.add_theme_constant_override("v_separation", UITheme.space(3))
	left.add_child(_list)
	_list.item_selected.connect(_select)
	_category.item_selected.connect(func(_i: int) -> void: _filter())
	_search.text_changed.connect(func(_query: String) -> void: _filter())

	var right := VBoxContainer.new()
	right.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	right.add_theme_constant_override("separation", UITheme.space(3))
	columns.add_child(right)
	var frame := TextureRect.new()
	frame.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	frame.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	frame.size_flags_vertical = Control.SIZE_EXPAND_FILL
	frame.custom_minimum_size = Vector2(300,190)
	right.add_child(frame)
	var viewport := SubViewport.new()
	viewport.size = Vector2i(1120, 630)
	frame.add_child(viewport)
	frame.texture = viewport.get_texture()
	viewport.add_child(_stage)
	_stage.bg_front.texture = VNStyle.make_vertical_scrim(Color("172442"), Color("ce947e"))
	_stage.bg_front.stretch_mode = TextureRect.STRETCH_SCALE
	_stage.bg_front.draw.connect(_landscape)
	var controls := HFlowContainer.new()
	controls.add_theme_constant_override("h_separation", UITheme.space(3))
	right.add_child(controls)
	for key in ["intensity","duration","x","y"]:
		var spin := SpinBox.new()
		spin.custom_minimum_size.x = UITheme.px(116)
		spin.suffix = "秒" if key=="duration" else "%"
		spin.value_changed.connect(func(_value: float) -> void: _play())
		var label: String = {"intensity":"强度", "duration":"时长", "x":"水平位置", "y":"垂直位置"}[key]
		controls.add_child(UIField.new(label,spin))
		_controls[key] = spin
	_info = UITheme.label("", "text_muted", "font_size_hud")
	_info.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	right.add_child(_info)
	var soft_row := HBoxContainer.new()
	soft_row.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	soft_row.add_theme_constant_override("separation", UITheme.space(3))
	footer.add_child(soft_row)
	_soft.accessibility_name = "柔和预览"
	_soft.tooltip_text = "减弱预览中的闪光和晃动，作品参数保持不变。"
	soft_row.add_child(UITheme.label(_soft.accessibility_name))
	soft_row.add_child(_soft)
	_soft.toggled.connect(func(_on: bool) -> void: _play())
	add_footer_button("重播", "secondary", "play").pressed.connect(_play)
	if editing:
		_insert = add_footer_button("插入此片段", "primary", "sparkles")
		_insert.pressed.connect(func() -> void:
			insert_requested.emit(_value())
			close()
		)
	opened.connect(_filter)


static func categories() -> Array:
	var groups := {}
	for spec in CATALOG.values():
		groups[spec.category] = true
	return groups.keys()


func _filter() -> void:
	var query := _search.text.strip_edges().to_lower()
	_list.clear()
	for id in CATALOG:
		var spec: Dictionary = CATALOG[id]
		if _category.selected > 0 and spec.category != _category.text:
			continue
		var terms: String = id + spec.label + spec.category + "".join(spec.get("cues", []))
		if not query.is_empty() and not terms.contains(query):
			continue
		var i := _list.add_item(spec.label)
		_list.set_item_metadata(i,id)
		_list.set_item_tooltip(i,"%s · %s" % [spec.category,id])
	if _insert:
		_insert.disabled = _list.item_count == 0
	if _list.item_count:
		_list.select(0)
		_select(0)
	else:
		_current = ""
		_play()
		_info.text = "当前分类没有匹配项，请换一个关键词或选择全部分类。"
		set_title(title_text, "没有找到特效")


func _select(index: int) -> void:
	_current = _list.get_item_metadata(index)
	var spec: Dictionary = CATALOG[_current]
	var ambient: bool = spec.kind == "persistent"
	set_title(title_text, "%s  /  %s    ·    %d / %d" % [spec.category, spec.label, index+1, _list.item_count])
	var defaults := {"intensity": .8, "duration": 0., "x": .5, "y": .69 if spec.get("anchor")=="feet" else .5}
	for key in _controls:
		var spin: SpinBox = _controls[key]
		spin.get_parent().visible = spec.params.has(key)
		if not spec.params.has(key):
			continue
		var limits: Dictionary = spec.params[key]
		var unit := 1. if key=="duration" else 100.
		spin.set_block_signals(true)
		spin.step = (.25 if ambient else .05) if key=="duration" else 1.
		spin.min_value = 0. if ambient and key=="duration" else limits.min * unit
		spin.max_value = limits.max * unit
		spin.value = limits.get("default",defaults[key]) * unit
		spin.set_block_signals(false)
	_info.text = "持续特效 · 时长为 0 时持续到场景结束。" if ambient else "瞬时特效 · 从选中片段开始播放一次。"
	if spec.has("anchor"):
		_info.text += " 位置从舞台左上角起算。"
	_info.text += "\n特效标签  " + " · ".join([_current] + spec.get("cues", []))
	_play()


func _value() -> Dictionary:
	var spec: Dictionary = CATALOG[_current]
	var params := {}
	for key in _controls:
		if spec.params.has(key):
			var v: float = _controls[key].value
			if key == "duration":
				if v > 0.:
					params[key] = maxf(v, spec.params.duration.min)
			else:
				params[key] = v/100.
	return {"effect":_current, "action":"start" if spec.kind=="persistent" else "trigger", "params":params}


func _play() -> void:
	if _repeat:
		_repeat.kill()
	_stage.clear_stage()
	if _current.is_empty():
		return
	var value := _value()
	var play := _stage.apply_visual_effect.bind(_current,value.action,value.params,_soft.button_pressed)
	play.call()
	if value.params.has("duration"):
		_repeat = create_tween().set_loops()
		_repeat.tween_interval(value.params.duration+1.)
		_repeat.tween_callback(play)


func _landscape() -> void:
	var bg := _stage.bg_front
	var moon := Vector2(817,141)
	for i in range(8,0,-1):
		bg.draw_circle(moon,54.+i*i*2.,Color("ffdec407"))
	bg.draw_circle(moon,51.,Color("fff1cd"))
	for i in 85:
		var spot := Vector2(fposmod(sin(i*12.9898)*43758.5,1120.),fposmod(cos(i)*625.,270.))
		bg.draw_circle(spot,1.+.58*sin(i),Color("ffeacf99"))
	for i in 3:
		var points := PackedVector2Array([Vector2(0,415+i*37)])
		for j in 281:
			var h := 304.+i*45.+48.*sin(j*.047+i*3.)+21.*cos(j*.114+i)+5.*sin(j*3.)+9.*sin(j*.34)
			points.append(Vector2(j*4,h))
		points.append(Vector2(1120,415+i*37))
		bg.draw_colored_polygon(points,[Color("51526a"),Color("353e5c"),Color("192c46")][i])
	bg.draw_rect(Rect2(0,440,1120,190),Color("304464"))
	for i in 120:
		var y := fposmod(sin(i*82.)*377.,195.)
		var x := 816.+sin(i*17.)*(24.+y*.61)
		bg.draw_line(Vector2(x,440.+y),Vector2(x+12.+y*.27,440.+y),Color("ffdeb345"),1.7,true)
