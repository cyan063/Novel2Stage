extends SceneTree

var actions: Array[String] = []


func _initialize() -> void:
	_run.call_deferred()


func _run() -> void:
	var bar := UIActivityBar.new()
	var layout := VBoxContainer.new()
	layout.size = Vector2(800, 650)
	root.add_child(layout)
	layout.add_child(bar)
	bar.job_control_requested.connect(func(action: String) -> void: actions.append(action))
	bar.play_requested.connect(func() -> void: actions.append("play"))
	bar.review_requested.connect(func() -> void: actions.append("review"))
	bar.start("章节生成")
	var job := {"generation": {"step": 3, "step_count": 4, "step_label": "识别对白与说话人",
		"chapters": 2, "requests": 5, "prompt_tokens": 901, "completion_tokens": 430,
		"reasoning_tokens": 112, "estimated_cost_cny": null}}
	job.generation.stage_detail = "判定说话人 · 2/5 批（40%）"
	bar.set_progress("章节生成", "理解说话人与情绪", 0.467)
	bar.update_generation(job)
	assert(bar._detail.text == job.generation.stage_detail and "46.7%" in bar._pct_lbl.text)
	await process_frame
	await process_frame
	assert(bar._icon.pivot_offset == bar._icon.size * 0.5 and bar._icon.size.x > 0)
	assert(bar._icon.rotation > 0.0 and bar._bar._phase > 0.0)
	assert(bar._bar._display_value > 0.0 and bar._bar._display_value < bar._bar.value)
	assert(bar._pause.is_visible_in_tree() and "3/4" in bar._title.text)
	assert("901" in bar._usage.text and "112" in bar._usage.text and "费用未知" in bar._usage.text)
	for width in [1280, 800]:
		layout.size.x = width
		bar.start("章节生成")
		bar.update_generation(job)
		await process_frame
		await process_frame
		var track := bar._bar.get_global_rect()
		for elapsed in [9.9, 10.0, 111.1, 888.8, 10000.0]:
			bar.set_progress("章节生成", "", 0.467, 0.0 if elapsed < 100 else elapsed / 100, elapsed)
			bar.update_generation(job)
			bar.log_line("正在生成")
			bar.log_line("已处理")
			await process_frame
			await process_frame
			assert(bar._bar.get_global_rect() == track)
			assert(bar.size.x == width and bar._title.size.x > 0, str([width, bar.size.x, bar._title.size.x, track]))
	bar._pause.pressed.emit()
	job.paused = true
	bar.update_generation(job)
	assert(bar._pause.text == "继续")
	assert(not bar.is_processing() and not bar._bar.is_processing())
	bar._pause.pressed.emit()
	job.paused = false
	bar.update_generation(job)
	assert(bar.is_processing() and bar._bar.is_processing())
	bar._cancel.pressed.emit()
	job.cancel_requested = true
	bar.update_generation(job)
	assert(bar._cancel.disabled and bar._pause.disabled)
	bar.set_idle("已取消")
	assert(not bar._generation.visible)
	assert(bar._icon.rotation == 0.0 and not bar._bar.is_processing())
	bar.finish("通过校验")
	bar.show_summary(job.generation, true)
	assert("费用未知" in bar._usage.text and "901" in bar._usage.text and "430" in bar._usage.text)
	assert("无新增请求" in UIActivityBar.text_receipt({"cache_hits": 2}))
	assert("用量不全" in UIActivityBar.text_receipt({"requests": 1, "unmetered_requests": 1}))
	assert("估算 ¥0.012300" in UIActivityBar.text_receipt({"requests": 3, "estimated_cost_cny": 0.0123}))
	assert(UIActivityBar.text_receipt({}).is_empty())
	bar.show_summary({"chapters": 2, "dialogues": 62, "pending_speakers": 2}, true)
	assert(not bar._pause.visible and bar._play.visible and "62" in bar._usage.text)
	bar._play.pressed.emit()
	bar._review.pressed.emit()
	assert(actions == ["pause", "resume", "cancel", "play", "review"])
	bar.set_idle()
	await process_frame
	await process_frame
	var collapsed := bar.size
	var progress_width := bar._progress_row.size.x
	assert(collapsed.x == 800)
	bar.start("匹配素材")
	assert(not bar._generation.visible)
	bar.update_generation({"kind": "rebuild_assets"}, true)
	assert(bar._pause.disabled and bar._cancel.disabled)
	await process_frame
	await process_frame
	assert(bar.size == collapsed and bar._progress_row.size.x == progress_width)
	var track_width := bar._bar.size.x
	assert(track_width > 0)
	bar.set_progress("匹配素材", "更新故事包素材", 0.5)
	bar.update_generation({"kind": "rebuild_assets"})
	assert(bar._title.text == "匹配素材" and bar._usage.text.is_empty())
	assert(bar._pause.is_visible_in_tree() and bar._cancel.is_visible_in_tree())
	await process_frame
	await process_frame
	assert(bar.size == collapsed and bar._bar.size.x == track_width)
	assert(bar._title.size.x > 0 and bar.get_global_rect().encloses(bar._toggle_btn.get_global_rect()))
	bar.toggle_log()
	await process_frame
	await process_frame
	var expanded := bar.size
	assert(expanded.y > collapsed.y)
	bar.sync_logs(["正在匹配".repeat(60), "正在校验"])
	bar.update_generation({"kind": "rebuild_assets", "paused": true})
	await process_frame
	assert(bar.size == expanded)
	bar.update_generation({"kind": "rebuild_assets"})
	assert(bar._title.text == "匹配素材")
	bar.finish("库命中 4 项")
	assert(bar._icon.rotation == 0.0 and not bar._bar.is_processing() and bar._bar.value == 1.0)
	await process_frame
	await process_frame
	assert(bar.size == expanded and not bar._cancel.is_visible_in_tree())
	bar.toggle_log()
	await process_frame
	await process_frame
	assert(bar.size == collapsed)
	bar.start("导入小说")
	bar.set_progress("导入小说", "等待处理", 0.0)
	assert(bar._bar.indeterminate and bar._bar.is_processing())
	UITheme.reduce_motion = true
	bar.refresh_theme()
	assert(not bar.is_processing() and not bar._bar.is_processing())
	bar.set_progress("导入小说", "正在读取", 0.6)
	assert(not bar._bar.is_processing() and bar._bar.value == 0.6)
	UITheme.reduce_motion = false
	bar.refresh_theme()
	bar.finish("读取失败", false)
	assert(not bar.is_processing() and not bar._bar.is_processing() and bar._bar.value == 0.6)
	layout.queue_free()
	await process_frame
	print("GENERATION_OK")
	quit(0)
