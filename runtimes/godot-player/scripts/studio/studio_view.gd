class_name StudioView
extends Panel
## Novel2Stage 桌面导演筹备台主界面（三阶段可视化工作流：切分选章 -> 选角堪景 -> 分镜审校与导出）。

signal play_package_requested(pack_path: String, start_scene: String)
signal home_requested
signal library_requested
signal model_state_changed(configured: bool, detail: String)
signal project_imported(project_id: String)

const ThemeRegistryScript = preload("res://scripts/core/theme_registry.gd")
const DaemonClientScript = preload("res://scripts/studio/daemon_client.gd")
const ImportDialogScript = preload("res://scripts/studio/import_dialog.gd")
const SettingsDialogScript = preload("res://scripts/studio/connection_center.gd")
const ArtPlan = preload("res://scripts/workshop/art_plan.gd")
const PortraitCaseViewerScript = preload("res://scripts/studio/portrait_case_viewer.gd")
const CharacterPanelScript = preload("res://scripts/studio/character_panel.gd")
const StoryboardPanelScript = preload("res://scripts/studio/storyboard_panel.gd")
const ExtensionsPanelScript = preload("res://scripts/studio/extensions_panel.gd")
const WorkshopPagesScript = preload("res://scripts/workshop/workshop_pages.gd")
const PageBarScript = preload("res://scripts/workshop/page_bar.gd")
const OverviewPageScript = preload("res://scripts/workshop/overview_page.gd")
const ChaptersPageScript = preload("res://scripts/workshop/chapters_page.gd")
const AssetsPageScript = preload("res://scripts/workshop/assets_page.gd")
const PortraitFramingModal = preload("res://scripts/workshop/portrait_framing_modal.gd")
const BackgroundInspector = preload("res://scripts/workshop/background_inspector.gd")
const ExplorationMapInspector = preload("res://scripts/workshop/exploration_map_inspector.gd")
const ExplorationWindowEditor = preload("res://scripts/workshop/exploration_window_editor.gd")
const LibraryViewScript = preload("res://scripts/workshop/library_view.gd")
const LibraryPicker = preload("res://scripts/workshop/library_picker.gd")
const PacksViewScript = preload("res://scripts/workshop/packs_view.gd")

const STAGE_LABELS: Dictionary = {
	"s0_ingest": "读取并分章",
	"s1_entities": "认识人物与地点",
	"s2_merge": "归并称谓与人设",
	"s3_scenes": "划分幕次与时空",
	"s4_annotate": "理解说话人与情绪",
	"exploration": "编排探索入口与人物对话",
	"s5_staging": "安排站位与走位",
	"s6_direction": "设计视听与转场",
	"s7_assets": "更新故事包素材",
	"s8_assemble": "合成可玩的故事包",
	"s9_validate": "检查故事包",
}

var _portrait_load_serial: int = 0
var _portrait_selection_serial: int = 0
var _portrait_versions: Dictionary = {}
var _candidate_loads: Dictionary = {}
var _portrait_candidate_pending: bool = false
var _background_job_pending: bool = false
var _image_sandbox_pending: bool = false
var _portrait_apply_pending: bool = false
var _portrait_adoption_pending: bool = false
var _asset_picker_layer: CanvasLayer
var daemon: Node
var _engine_connecting := false
var plugin_host: Node
var status_chip: UIChip
var theme_selector: OptionButton
var shelf_box: VBoxContainer
var project_list: Object
var project_header_lbl: Label
var activity: UIActivityBar
var step_tabs: TabContainer
var bottom_bar: HBoxContainer
var _shelf_cards: Array[UIBookCard] = []
var _selected_project_index: int = -1
var _empty_state: UIEmptyState
var _bg: ColorRect

var char_panel: Control
var storyboard_panel: Control
var extensions_panel: Control

var import_dialog: Control
var settings_dialog: Control
var portrait_case_viewer: Control
var _transient_portrait: Dictionary = {}
var _transient_portrait_tex: Texture2D
var _portrait_case_requests: Dictionary = {}
var _portrait_case_open_serial: int = 0
var _opening_settings: bool = false
var open_pack_dialog: FileDialog
var _opening_web := false
var _opening_export := false
var _export_parent := ""

var _projects: Array = []
var _current_project: Dictionary = {}
var _themes: Array = []
var _theme_ids: Array[String] = []
var _polling_job_id: String = ""
var _control_pending: String = ""
var _control_epoch: int = 0
var _character_merge_pending: bool = false
var model_configured: bool = false
var model_detail := ""
var _text_setup := UIButton.new("", "secondary", "shield")
var _offline_text: bool = true
var pages: RefCounted
var page_bar: HFlowContainer
var overview_page: Control
var plan_page: Control
var _preset_names: Dictionary = {}
var _packs_project_id := ""
var _library_project_id := ""
var _library_cache := {}
var _library_refresh_serial := 0
var _library_pages := {}
var _library_previews := {}
var chapters_page: Control
var assets_page: Control
var library_view: Control
var packs_view: Control
signal library_back_requested
signal packs_back_requested
signal fx_packs_requested
signal page_request_settled
var _page_to_tab_index: Dictionary = {}
var _current_page: String = "overview"
var _loaded_pages: Dictionary = {}
var _page_requests: Dictionary = {}
var _page_request_serial: int = 0
var _inbox_count: int = 0
var _inbox_current: bool = false
var _inbox_request_serial: int = 0
var _refresh_projects_busy: bool = false
var project_catalog_loaded: bool = false
var _overview_project_id: String = ""
var _overview_refresh_serial: int = 0
var _character_refresh_serial: int = 0
var _character_portrait_revisions: Dictionary = {}
var _chapters_refresh_serial: int = 0
var _assets_refresh_serial: int = 0
var _library_preview_serial: int = 0
var _project_selection_serial: int = 0
var _stage_refresh_serial: int = 0
var _scene_request_serial: int = 0
var _snapshot_request_serial: int = 0
var _story_chapter_selection: Dictionary = {}
var _job_busy: bool = false


func _init() -> void:
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_build_layout()


func _build_layout() -> void:
	add_to_group(UITheme.GROUP)
	_bg = ColorRect.new()
	_bg.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_bg.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(_bg)

	var viewport_scroll: ScrollContainer = ScrollContainer.new()
	viewport_scroll.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	viewport_scroll.offset_left = 20
	viewport_scroll.offset_top = 14
	viewport_scroll.offset_right = -20
	viewport_scroll.offset_bottom = -14
	viewport_scroll.follow_focus = true
	add_child(viewport_scroll)
	var root_v: VBoxContainer = VBoxContainer.new()
	root_v.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	root_v.size_flags_vertical = Control.SIZE_EXPAND_FILL
	root_v.add_theme_constant_override("separation", UITheme.space(3))
	viewport_scroll.add_child(root_v)

	# ---------------- 顶栏 ----------------
	var top_h: HFlowContainer = HFlowContainer.new()
	top_h.add_theme_constant_override("h_separation", UITheme.space(3))
	top_h.add_theme_constant_override("v_separation", UITheme.space(2))
	root_v.add_child(top_h)

	var home_btn: UIButton = UIButton.new("大厅", "ghost", "home")
	home_btn.tooltip_text = "返回大厅"
	home_btn.pressed.connect(func() -> void: home_requested.emit())
	top_h.add_child(home_btn)
	var brand_icon: UIIcon = UIIcon.new("clapperboard", "accent", 26)
	top_h.add_child(brand_icon)
	var brand: UILabel = UILabel.new("作品工坊", "text_primary", "font_size_title", true, "title")
	brand.add_theme_font_size_override("font_size", UITheme.fsize("font_size_title") - 18)
	top_h.add_child(brand)
	status_chip = UIChip.new("正在启动本地引擎…", "warning", "loader")
	status_chip.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	top_h.add_child(status_chip)
	_text_setup.hide()
	_text_setup.pressed.connect(_open_settings.bind("text"))
	top_h.add_child(_text_setup)

	var spacer: Control = Control.new()
	spacer.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	top_h.add_child(spacer)

	# 导入新小说与游玩外部故事包统一收敛至主界面大厅，工坊顶栏专注于当前作品编辑

	theme_selector = OptionButton.new()
	theme_selector.tooltip_text = "客户端界面主题"
	theme_selector.item_selected.connect(_on_theme_selected)
	top_h.add_child(theme_selector)

	var set_btn: UIButton = UIButton.new("", "icon", "settings")
	set_btn.tooltip_text = "模型与全局设置"
	set_btn.pressed.connect(_open_settings)
	top_h.add_child(set_btn)
	var ref_btn: UIButton = UIButton.new("", "icon", "refresh-cw")
	ref_btn.tooltip_text = "刷新作品列表"
	ref_btn.pressed.connect(func() -> void:
		_invalidate_pages()
		await refresh_projects()
	)
	top_h.add_child(ref_btn)

	# ---------------- 主体：书架 + 工作台 ----------------
	var main_h: HBoxContainer = HBoxContainer.new()
	main_h.size_flags_vertical = Control.SIZE_EXPAND_FILL
	main_h.add_theme_constant_override("separation", UITheme.space(4))
	root_v.add_child(main_h)

	var shelf_card: UIPanel = UIPanel.new("card", {"pad_h": float(UITheme.space(3)), "pad_v": float(UITheme.space(3))})
	shelf_card.custom_minimum_size = Vector2(UITheme.px(290), 0)
	shelf_card.visible = false
	main_h.add_child(shelf_card)
	var shelf_v: VBoxContainer = VBoxContainer.new()
	shelf_v.add_theme_constant_override("separation", UITheme.space(2))
	shelf_card.add_child(shelf_v)
	var shelf_head: HBoxContainer = HBoxContainer.new()
	shelf_v.add_child(shelf_head)
	var shelf_title: UILabel = UILabel.new("作品书架", "text_primary", "font_size_base", true, "title")
	shelf_title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	shelf_head.add_child(shelf_title)
	var shelf_scroll: ScrollContainer = ScrollContainer.new()
	shelf_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	shelf_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	shelf_v.add_child(shelf_scroll)
	shelf_box = VBoxContainer.new()
	shelf_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	shelf_box.add_theme_constant_override("separation", UITheme.space(1))
	shelf_scroll.add_child(shelf_box)
	project_list = _ShelfFacade.new(self)

	var work_v: VBoxContainer = VBoxContainer.new()
	work_v.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	work_v.add_theme_constant_override("separation", UITheme.space(3))
	main_h.add_child(work_v)

	var proj_bar: UIPanel = UIPanel.new("card", {"pad_h": float(UITheme.space(4)), "pad_v": float(UITheme.space(2))})
	work_v.add_child(proj_bar)
	project_header_lbl = UILabel.new("", "text_primary", "font_size_base", true, "title")
	project_header_lbl.text = "导入一部小说开始改编，或在左侧书架选择已有作品。"
	project_header_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	proj_bar.add_child(project_header_lbl)



	step_tabs = TabContainer.new()
	step_tabs.tabs_visible = false
	step_tabs.custom_minimum_size.y = UITheme.px(180)
	step_tabs.size_flags_vertical = Control.SIZE_EXPAND_FILL
	step_tabs.tab_changed.connect(_on_step_tab_changed)
	work_v.add_child(step_tabs)

	overview_page = OverviewPageScript.new()
	overview_page.name = "overview"
	overview_page.next_step_requested.connect(_on_overview_next_step)
	overview_page.quick_start.pressed.connect(_open_quick_start)
	overview_page.quick_trial.pressed.connect(_start_quick_trial.bind([0]))
	overview_page.project_settings.pressed.connect(_open_project_settings)
	overview_page.quick_play.pressed.connect(_on_play_pressed)
	overview_page.quick_web.pressed.connect(preview_web)
	overview_page.quick_publish.pressed.connect(_show_export_dialog)
	overview_page.progress_link_requested.connect(_on_overview_progress_link)
	overview_page.inbox_action_requested.connect(_on_inbox_action)
	overview_page.story_brief_saved.connect(_on_save_story_brief)
	overview_page.story_brief_requested.connect(_confirm_story_brief)
	overview_page.publish_section.play_requested.connect(_on_play_pressed)
	overview_page.publish_section.web_requested.connect(preview_web)
	overview_page.publish_section.export_requested.connect(_show_export_dialog)
	overview_page.publish_section.check_jump_requested.connect(_on_overview_next_step)
	step_tabs.add_child(overview_page)

	if WorkshopPagesScript.work_plan_enabled():
		plan_page = load("res://scripts/workshop/plan_page.gd").new()
		plan_page.name = "plan"
		plan_page.save_requested.connect(func(changes: Dictionary) -> void: await _post_pack_plan("packs", changes))
		plan_page.preset_applied.connect(func(id: String) -> void: await _post_pack_plan("preset", {"preset": id}))
		plan_page.library_requested.connect(library_requested.emit)
		plan_page.extensions_requested.connect(fx_packs_requested.emit)
		step_tabs.add_child(plan_page)

	chapters_page = ChaptersPageScript.new()
	chapters_page.name = "chapters"
	chapters_page.trial_requested.connect(_start_quick_trial)
	chapters_page.generate_requested.connect(func(indices: Array, force: bool) -> void:
		_on_generate_chapters(indices, false, force)
	)
	chapters_page.art_btn.pressed.connect(func() -> void:
		var ids: Array = chapters_page.selected_art_chapters()
		if not ids.is_empty():
			_open_quick_start({}, ids)
	)
	chapters_page.open_settings_requested.connect(_open_settings)
	chapters_page.estimate_requested.connect(_on_estimate_chapters)
	chapters_page.play_requested.connect(_on_play_chapter_pressed)
	chapters_page.fill_visuals_requested.connect(func(subpage: String) -> void: _on_overview_progress_link("assets", subpage))
	step_tabs.add_child(chapters_page)

	assets_page = AssetsPageScript.new()
	assets_page.name = "assets"
	assets_page.generate_requested.connect(_on_generate_assets)
	assets_page.art_plan.pressed.connect(_open_art_plan.bind(assets_page.art_plan))
	assets_page.resume_preview_requested.connect(func(indices: Array) -> void:
		await _on_generate_chapters(indices, false, false, "reuse")
	)
	assets_page.open_chapters_requested.connect(func() -> void: open_page("chapters"))
	assets_page.portrait_scope_changed.connect(_load_portrait_scope)
	assets_page.candidate_image_requested.connect(_load_portrait_candidate)
	assets_page.portrait_image_requested.connect(_open_inspector_portrait_image)
	assets_page.history_image_requested.connect(_load_portrait_version)
	assets_page.portrait_version_requested.connect(_on_change_portrait_version)
	assets_page.portrait_facing_requested.connect(_on_change_portrait_facing)
	assets_page.style_reference_preview_requested.connect(_load_style_reference_preview)
	assets_page.prompt_save_requested.connect(_on_save_portrait_prompt)
	assets_page.estimate_requested.connect(_on_estimate_assets)
	assets_page.variant_candidates_debug_requested.connect(_on_make_variant_candidates_debug)
	assets_page.image_models_requested.connect(func(on_result: Callable) -> void:
		var res: Dictionary = await daemon.request_json("POST", "/api/studio/settings/list-image-models", {})
		if on_result.is_valid():
			on_result.call(res)
	)
	assets_page.stature_save_requested.connect(_on_save_character_stature)
	assets_page.adopt_requested.connect(_on_adopt_candidate)
	assets_page.framing_requested.connect(_open_portrait_framing)
	assets_page.candidate_delete_requested.connect(_on_delete_candidate)
	assets_page.importance_requested.connect(_on_set_importance)
	assets_page.rebuild_requested.connect(_on_rebuild_assets)
	assets_page.match_requested.connect(func(scope: String) -> void:
		await _apply_assets(current_project_id(), scope, "", true)
	)
	assets_page.open_connection_requested.connect(_open_settings.bind("image"))
	assets_page.open_library_requested.connect(func() -> void: library_requested.emit())
	assets_page.fx_library_requested.connect(_open_fx_library)
	assets_page.fx_packs_requested.connect(fx_packs_requested.emit)
	assets_page.library_select_requested.connect(_open_library_picker)
	assets_page.background_editor_requested.connect(_open_background_editor)
	assets_page.background_batch_requested.connect(_generate_background_batch)
	assets_page.exploration_map_ready.connect(_bind_exploration_map)
	assets_page.enable_debug_backend_requested.connect(_on_enable_debug_image_backend)
	step_tabs.add_child(assets_page)

	char_panel = CharacterPanelScript.new()
	char_panel.name = "cast"
	char_panel.override_submitted.connect(_on_single_override)
	char_panel.override_deleted.connect(_on_delete_override)
	char_panel.portrait_preview_requested.connect(_on_char_portrait_preview_requested)
	char_panel.portrait_image_requested.connect(_open_inspector_portrait_image)
	char_panel.review_requested.connect(_open_generation_review)
	char_panel.preview_scope_requested.connect(func(scope: String) -> void:
		char_panel.begin_loading()
		await _refresh_characters(scope)
	)
	step_tabs.add_child(char_panel)

	storyboard_panel = StoryboardPanelScript.new()
	storyboard_panel.name = "board"
	storyboard_panel.scene_selected.connect(_on_storyboard_scene_selected)
	storyboard_panel.segment_selected.connect(_on_storyboard_segment_selected)
	storyboard_panel.override_submitted.connect(_on_single_override)
	storyboard_panel.exploration_requested.connect(_open_exploration_window)
	storyboard_panel.overrides_batch_submitted.connect(_on_batch_overrides)
	storyboard_panel.rebuild_scene_requested.connect(func(sid: String) -> void:
		_start_job("build_story", _offline_text, true, [sid])
	)
	storyboard_panel.select_chapters_requested.connect(_on_select_story_chapters)
	storyboard_panel.generate_chapter_requested.connect(func(index: int, regenerate: bool) -> void:
		await _on_generate_chapters([index], true, regenerate)
	)
	storyboard_panel.play_full_requested.connect(_on_play_pressed)
	storyboard_panel.play_scene_requested.connect(_on_play_scene_pressed)
	storyboard_panel.slot_portrait_requested.connect(_on_slot_portrait_requested)
	for page in [assets_page, char_panel, storyboard_panel]:
		page.outfits_requested.connect(_open_outfits)
	storyboard_panel.inbox_action_requested.connect(_on_inbox_action)
	step_tabs.add_child(storyboard_panel)

	extensions_panel = ExtensionsPanelScript.new()
	extensions_panel.name = "tools"
	extensions_panel.run_tool_requested.connect(_on_run_studio_tool)
	step_tabs.add_child(extensions_panel)

	page_bar = PageBarScript.new()
	root_v.add_child(page_bar)
	_register_core_pages()
	page_bar.page_selected.connect(open_page)

	activity = UIActivityBar.new()
	root_v.add_child(activity)
	activity.job_control_requested.connect(_control_generation)
	activity.play_requested.connect(_on_play_pressed)
	activity.review_requested.connect(_open_generation_review)

	var modal_layer: CanvasLayer = CanvasLayer.new()
	modal_layer.layer = 18
	add_child(modal_layer)
	chapters_page.modal_layer = modal_layer

	import_dialog = ImportDialogScript.new()
	import_dialog.submitted.connect(_on_import_submitted)
	import_dialog.preview_requested.connect(_on_import_preview)
	modal_layer.add_child(import_dialog)

	settings_dialog = SettingsDialogScript.new()
	settings_dialog.save_requested.connect(_on_save_settings)
	settings_dialog.probe_requested.connect(_on_probe_settings)
	settings_dialog.backend_test_requested.connect(_on_backend_test)
	settings_dialog.confirm_remote_requested.connect(_on_confirm_remote)
	settings_dialog.fetch_models_requested.connect(_on_fetch_models_requested)
	settings_dialog.sync_image_from_text_requested.connect(_on_sync_image_from_text)
	settings_dialog.fetch_image_models_requested.connect(_on_fetch_image_models)
	settings_dialog.image_sandbox_requested.connect(_on_run_image_sandbox)
	settings_dialog.portrait_cases_requested.connect(_open_portrait_cases)
	var settings_layer: CanvasLayer = CanvasLayer.new()
	settings_layer.layer = AssetsPageScript.INSPECTOR_LAYER + 1
	add_child(settings_layer)
	settings_layer.add_child(settings_dialog)
	portrait_case_viewer = PortraitCaseViewerScript.new()
	portrait_case_viewer.image_requested.connect(_load_portrait_case)
	settings_layer.add_child(portrait_case_viewer)

	open_pack_dialog = FileDialog.new()
	open_pack_dialog.file_mode = FileDialog.FILE_MODE_OPEN_FILE
	open_pack_dialog.title = "导入故事包"
	open_pack_dialog.access = FileDialog.ACCESS_FILESYSTEM
	open_pack_dialog.use_native_dialog = true
	open_pack_dialog.filters = PackedStringArray(["*.storypack, manifest.json ; 故事包文件"])
	open_pack_dialog.file_selected.connect(_on_external_pack_picked)
	add_child(open_pack_dialog)

	refresh_theme()


## 页面 id -> 旧步骤容器索引；新增页面只需在此登记，旧面板内部不变。
func _register_core_pages() -> void:
	pages = WorkshopPagesScript.new()
	pages.register({"id": "overview", "title": "概览", "icon": "layout-dashboard", "order": 0, "hint": "作品简介与设置、工作进展、待确认和导出"})
	if plan_page != null:
		pages.register({"id": "plan", "title": "作品方案", "icon": "layers", "order": 5, "hint": "题材预设、改编与美术风格、配乐偏好、特效和素材来源"})
	pages.register({"id": "chapters", "title": "章节", "icon": "book-open", "order": 10, "hint": "选择要处理的章节与模型"})
	pages.register({"id": "characters", "title": "角色", "icon": "users", "order": 20, "hint": "人物、地点与默认立绘预览"})
	pages.register({"id": "assets", "title": "素材", "icon": "image", "order": 30, "hint": "立绘、背景、音乐、特效、配音"})
	pages.register({"id": "stage", "title": "演出", "icon": "clapperboard", "order": 40, "hint": "场次、台本与 7 槽位站位"})
	_page_to_tab_index = {
		"overview": _tab_of(overview_page),
		"chapters": _tab_of(chapters_page),
		"characters": _tab_of(char_panel),
		"stage": _tab_of(storyboard_panel),
		"assets": _tab_of(assets_page),
		"tools": _tab_of(extensions_panel),
	}
	if plan_page != null:
		_page_to_tab_index["plan"] = _tab_of(plan_page)
	step_tabs.current_tab = int(_page_to_tab_index["overview"])
	page_bar.bind(pages)
	page_bar.set_current(_current_page)


func _sync_page_bar_from_tab() -> void:
	if page_bar != null:
		page_bar.set_current(_current_page)


## 旧代码按索引直接切换 step_tabs；这里把索引反查为页面 id，保持页面栏高亮一致。
func _on_step_tab_changed(idx: int) -> void:
	for page_id in _page_to_tab_index.keys():
		if int(_page_to_tab_index[page_id]) == idx:
			_current_page = str(page_id)
			if is_instance_valid(activity):
				activity.set_reviews_visible(_current_page != "assets")
			if page_bar != null:
				page_bar.set_current(_current_page)
			return


func _tab_of(node: Control) -> int:
	return node.get_index() if node != null and node.get_parent() == step_tabs else -1


func open_page(page_id: String, focus_chapter: Variant = null) -> void:
	if pages == null:
		return
	# 兼容服务端下一步和已保存的发布入口。
	var focus_publish: bool = page_id == "publish"
	if focus_publish or (page_id == "plan" and plan_page == null):
		page_id = "overview"
	if not pages.has_page(page_id) and page_id != "tools":
		return
	var info: Dictionary = pages.get_page(page_id)
	if not info.is_empty() and bool(info.get("locked", false)):
		return
	var tab_idx: int = int(_page_to_tab_index.get(page_id, -1))
	if tab_idx < 0 or tab_idx >= step_tabs.get_tab_count():
		return
	if page_id != "chapters":
		_story_chapter_selection.clear()
	_current_page = page_id
	step_tabs.current_tab = tab_idx
	page_bar.set_current(page_id)
	_sync_page_bar_from_tab()
	await _load_page_data(page_id, focus_chapter)
	if focus_publish and _current_page == "overview":
		overview_page.focus_section("publish")


func _on_overview_next_step(page_id: String) -> void:
	if page_id == "overview":
		if current_project_id() == "":
			import_dialog.open_modal()
		else:
			overview_page.focus_section("inbox")
		return
	await open_page(page_id)


func _on_overview_progress_link(page_id: String, subpage: String) -> void:
	if subpage == "fx":
		_open_fx_library()
		return
	if page_id == "assets":
		assets_page.select_subpage(subpage)
	await open_page(page_id)


func _open_fx_library() -> void:
	var dialog := preload("res://scripts/workshop/fx_library.gd").new()
	add_child(dialog)
	dialog.restore_focus_on_close(get_viewport().gui_get_focus_owner())
	dialog.closed.connect(dialog.queue_free)
	dialog.open()


func refresh_current_page(force: bool = true) -> void:
	await _load_page_data(_current_page, null, force)


func _load_page_data(page_id: String, focus_chapter: Variant = null, force: bool = false) -> void:
	if not force and _loaded_pages.has(page_id):
		if page_id == "stage" and focus_chapter is int:
			storyboard_panel.focus_chapter(focus_chapter)
		elif page_id == "characters":
			char_panel.refresh_selected_portrait()
		return
	var pending: int = int(_page_requests.get(page_id, 0))
	if not force and pending != 0:
		var project_serial: int = _project_selection_serial
		while _page_requests.get(page_id) == pending:
			await page_request_settled
		if project_serial == _project_selection_serial and _loaded_pages.has(page_id):
			if page_id == "stage" and focus_chapter is int:
				storyboard_panel.focus_chapter(focus_chapter)
		return

	_page_request_serial += 1
	var ticket: int = _page_request_serial
	_page_requests[page_id] = ticket
	var loading: bool = not _loaded_pages.has(page_id) and not current_project_id().is_empty()
	var ready: bool = false
	match page_id:
		"overview":
			if loading:
				overview_page.set_load_message("正在加载作品概览…", true)
			ready = await _refresh_overview()
		"plan":
			var pid := current_project_id()
			if pid.is_empty():
				plan_page.show_message("请先打开作品。")
			else:
				plan_page.show_message("正在读取作品方案…")
				var data: Dictionary = await daemon.request_json("GET", "/api/studio/packs?project_id=" + pid.uri_encode())
				if _page_requests.get(page_id) == ticket and pid == current_project_id():
					ready = data.get("_status") == 200 and data.get("active") is Dictionary
					if ready:
						plan_page.set_plan(data)
					else:
						plan_page.show_message("作品方案读取失败，请刷新后重试。", "danger")
		"chapters":
			if loading:
				chapters_page.set_load_message("正在加载章节…", true)
			ready = await _refresh_chapters()
		"characters":
			if loading:
				char_panel.begin_loading()
			ready = await _refresh_characters()
		"stage":
			if loading:
				storyboard_panel.begin_loading()
			ready = await _refresh_stage(focus_chapter)
		"assets":
			if loading:
				assets_page.begin_loading()
			ready = await _refresh_assets()
	if _page_requests.get(page_id) == ticket:
		_page_requests.erase(page_id)
		if ready:
			_loaded_pages[page_id] = true
	page_request_settled.emit()


func _invalidate_pages(page_ids: Array = WorkshopPagesScript.CORE_PAGES, inbox_changed: bool = true) -> void:
	for id: String in page_ids:
		_loaded_pages.erase(id)
		_page_requests.erase(id)
		match id:
			"overview":
				_overview_refresh_serial += 1
				overview_page.set_load_message("")
			"chapters":
				_chapters_refresh_serial += 1
				chapters_page.set_load_message("")
			"characters":
				_character_refresh_serial += 1
			"assets":
				_assets_refresh_serial += 1
			"stage":
				_stage_refresh_serial += 1
				_scene_request_serial += 1
				_snapshot_request_serial += 1
				storyboard_panel.invalidate_portrait_previews()
	if inbox_changed:
		_inbox_current = false
		_inbox_request_serial += 1
	page_request_settled.emit()


func _refresh_overview() -> bool:
	var pid: String = current_project_id()
	_overview_refresh_serial += 1
	var serial: int = _overview_refresh_serial
	if pid != _overview_project_id:
		_overview_project_id = pid
		overview_page.reset_scroll()
		overview_page.set_inbox({})
		overview_page.set_plan([])
		overview_page.set_story_brief(null, true)
	if pid.is_empty():
		overview_page.set_next_step({"title": "导入一部小说", "detail": "在大厅点击“导入小说”，或在作品库选择已有作品", "page": "overview", "cta": "导入"})
		overview_page.set_progress_links({}, false)
		overview_page.publish_section.set_checks({"status_text": "请选择作品"})
		overview_page.set_load_message("")
		return false
	var base: String = "/api/studio/projects/" + pid.uri_encode()
	var overview: Dictionary = {}
	if daemon != null and daemon.is_ready:
		overview = await daemon.request_json("GET", base + "/overview")
	if serial != _overview_refresh_serial or pid != current_project_id():
		return false
	if int(overview.get("_status", 0)) != 200:
		if not _loaded_pages.has("overview"):
			overview_page.set_load_message("概览读取失败，请重新打开本页。")
		return false
	var ch: Dictionary = overview.get("chapters", {})
	var ib: Dictionary = overview.get("inbox", {})
	var wk: Dictionary = overview.get("work", {})
	var checks: Dictionary = overview.get("publish", {})
	var playable: bool = bool(checks.get("playable", false))
	overview_page.set_next_step(ch.get("next_step", {}))
	overview_page.set_inbox(ib)
	_sync_inbox_badges_and_panels(ib)
	_inbox_current = true
	overview_page.set_plan(_plan_rows(wk))
	overview_page.set_story_brief(wk.get("story_brief"))
	overview_page.publish_section.set_checks(checks)
	overview_page.set_progress_links(_overview_status(ch, {"_status": -1}, playable), true)
	overview_page.set_load_message("")
	if playable:
		_refresh_overview_coverage(base, serial, ch)
	return true


func _refresh_overview_coverage(path: String, serial: int, chapters: Dictionary) -> void:
	var assets: Dictionary = await daemon.request_json("GET", path + "/assets")
	if serial == _overview_refresh_serial:
		overview_page.set_progress_links(_overview_status(chapters, assets, true), true)


func _confirm_story_brief() -> void:
	if _offline_text:
		await _open_settings("text")
		settings_dialog.set_status("自动提炼简介需要可用的文本模型。离线时可以手动填写简介。", "warning")
		return
	var pid := current_project_id()
	var dialog := UIModal.new("使用全书提炼简介？", "向文本模型发送内容", "wand-2", Vector2(480, 296))
	var detail := UITheme.label("这会发送全书选段、目录和已有角色与地点，可能含未选章节，短篇可能发送全文。模型服务可能收费。也可以取消并手写简介。", "text_primary")
	detail.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	dialog.body.add_child(detail)
	var cancel := dialog.add_footer_button("取消")
	cancel.pressed.connect(dialog.close)
	var proceed := dialog.add_footer_button("确认发送", "primary")
	proceed.pressed.connect(func() -> void:
		dialog.close()
		if not pid.is_empty() and current_project_id() == pid and not _job_busy:
			_start_job("draft_story_brief", false, false)
	)
	import_dialog.get_parent().add_child(dialog)
	dialog.closed.connect(dialog.queue_free)
	dialog.open()
	cancel.grab_focus()


func _generation_plan(trigger: UIButton, chapter_ids: Array = []) -> Dictionary:
	var pid := current_project_id()
	var serial := _project_selection_serial
	if pid.is_empty() or _job_busy or trigger.disabled or not trigger.is_visible_in_tree():
		return {}
	var title := trigger.text
	trigger.disabled = true
	trigger.text = "正在估算…"
	var url := "/api/studio/projects/%s/quick-start" % pid.uri_encode()
	var scoped := not chapter_ids.is_empty()
	var plan: Dictionary = await daemon.request_json("POST" if scoped else "GET", url, {"chapter_ids": chapter_ids} if scoped else null)
	trigger.text = title
	trigger.disabled = _job_busy or (scoped and chapters_page.selected_art_chapters().is_empty())
	if scoped and chapter_ids != chapters_page.selected_art_chapters():
		return {}
	if serial != _project_selection_serial or _job_busy or not trigger.is_visible_in_tree():
		return {}
	if int(plan.get("_status", 0)) != 200:
		activity.finish("费用估算失败：" + str(plan.get("error", "请重试")), false)
		return {}
	return plan


func _open_art_plan(trigger: UIButton) -> void:
	var plan := await _generation_plan(trigger)
	if plan.is_empty():
		return
	if not plan.has("art_plan"):
		activity.finish("请重启工坊服务后查看美术制作计划", false)
		return
	var dialog := ArtPlan.new(plan.art_plan)
	_add_art_style(dialog, plan.masters)
	import_dialog.get_parent().add_child(dialog)
	dialog.restore_focus_on_close(trigger)
	dialog.closed.connect(dialog.queue_free)
	dialog.price_requested.connect(_open_settings.bind("budget"))
	dialog.chapters_requested.connect(open_page.bind("chapters"))
	dialog.open()


func _open_quick_start(previous: Dictionary = {}, chapter_ids: Array = []) -> void:
	var scoped := not chapter_ids.is_empty()
	var trigger: UIButton = chapters_page.art_btn if scoped else overview_page.quick_start
	var plan := await _generation_plan(trigger, chapter_ids)
	if plan.is_empty():
		return
	if scoped and (plan.get("masters", {}).get("chapter_ids") != chapter_ids or plan.has("redo_chapters") or not plan.chapter_indices.is_empty()):
		activity.finish("选章范围已变化，请重新查看费用", false)
		return
	var pid := current_project_id()
	var serial := _project_selection_serial
	var dialog := preload("res://scripts/workshop/quick_start.gd").new(plan, _offline_text, not previous.is_empty())
	_add_art_style(dialog, plan.masters.get("redo", plan.masters))
	if not previous.is_empty():
		dialog.portraits.button_pressed = previous.portraits and not dialog.portraits.disabled and not dialog._redo
		dialog.backgrounds.button_pressed = previous.backgrounds and not dialog.backgrounds.disabled
		dialog.illustrations.button_pressed = previous.cg and not dialog.illustrations.disabled
		dialog._looks.button_pressed = previous.outfits
		if not dialog._tier.disabled:
			dialog._tier.select(previous.tier)
		dialog._update()
	import_dialog.get_parent().add_child(dialog)
	dialog.restore_focus_on_close(trigger)
	dialog.closed.connect(dialog.queue_free)
	dialog.settings_requested.connect(_open_settings.bind("image"))
	dialog.confirmed.connect(func(story: bool, art: bool) -> void:
		if serial != _project_selection_serial or not trigger.is_visible_in_tree() or _job_busy:
			return
		if scoped and chapter_ids != chapters_page.selected_art_chapters():
			activity.finish("勾选的章节已变化，请重新查看费用", false)
			return
		if story:
			var selected := {"portraits":dialog.portraits.button_pressed, "backgrounds":dialog.backgrounds.button_pressed,
				"cg":dialog.illustrations.button_pressed, "outfits":dialog._looks.button_pressed, "tier":dialog._tier.selected}
			var chapters: Dictionary = plan.get("redo_chapters", plan)
			var ok := await _on_generate_chapters(chapters.chapter_indices, false, plan.has("redo_chapters"))
			if ok and art and serial == _project_selection_serial:
				_open_quick_start(selected)
		elif art:
			_generate_art(pid, dialog.selected_plan(), dialog.portraits.button_pressed, dialog.media_batches())
	)
	dialog.open()


func _add_art_style(dialog: UIModal, masters: Dictionary) -> void:
	if not WorkshopPagesScript.work_plan_enabled():
		return
	var pid := current_project_id()
	var serial := _project_selection_serial
	var button := UIButton.new("", "secondary", "image")
	var refresh := func() -> void:
		var text := str(masters.get("visual_style", ""))
		var image := str(masters.get("style_reference", {}).get("label", ""))
		button.text = "作品画风" + (" · 有参考图" if image else "") + " · " + (text.left(18) + ("…" if text.length() > 18 else "") if text else "选题材或自定义")
		button.tooltip_text = (image + "\n" + text).strip_edges()
	button.clip_text = true
	refresh.call()
	dialog.body.add_child(button)
	dialog.body.move_child(button, 0)
	button.pressed.connect(func() -> void:
		button.disabled = true
		var data: Dictionary = await daemon.request_json("GET", "/api/studio/packs?project_id=" + pid.uri_encode())
		if not is_instance_valid(button) or serial != _project_selection_serial:
			return
		button.disabled = false
		if int(data.get("_status", 0)) != 200:
			button.text = "读取画风失败 · 点击重试"
			return
		var modal := preload("res://scripts/workshop/art_style.gd").new(data)
		modal.reference.preview_requested.connect(_load_style_reference_preview.bind(modal.reference))
		dialog.add_child(modal)
		modal.restore_focus_on_close(button)
		modal.closed.connect(modal.queue_free)
		modal.save_requested.connect(func(change: Dictionary) -> void:
			if serial != _project_selection_serial:
				return
			var result: Dictionary = await daemon.request_json("POST", "/api/studio/projects/%s/assets/packs" % pid.uri_encode(), change)
			if serial != _project_selection_serial:
				return
			if int(result.get("_status", 0)) == 200:
				masters.visual_style = result.visual_style
				masters.style_reference = result.get("style_reference", {})
				_invalidate_pages(["overview", "assets", "plan"], false)
				if is_instance_valid(button):
					refresh.call()
				if is_instance_valid(modal):
					modal.close()
			elif is_instance_valid(modal):
				modal.show_error(str(result.get("error", "画风保存失败，请重试")))
		)
		modal.open()
		var digest := str(data.get("style_reference", {}).get("sha256", ""))
		if not digest.is_empty():
			var preview: Texture2D = await daemon.request_texture("/api/studio/projects/%s/assets/style-reference?sha256=%s" % [pid.uri_encode(), digest.uri_encode()])
			if is_instance_valid(modal) and serial == _project_selection_serial:
				modal.reference.set_preview(preview, 0)
				if preview == null:
					modal.status.text = "参考图不可用，请重新选择或移除。"
	)


func _generate_art(pid: String, masters: Dictionary, portraits: bool, batches: Array) -> void:
	if not _polling_job_id.is_empty() or _portrait_apply_pending or _portrait_adoption_pending or _background_job_pending:
		activity.finish("请等待当前素材操作完成", false)
		return
	var serial := _project_selection_serial
	var tasks := []
	if portraits:
		tasks.append(["masters", masters, "生成立绘"])
	for locations in batches:
		var quote := {"backend":masters.backend, "model":masters.model, "unit_price":masters.estimate.unit_price, "count":locations.size()}
		if masters.has("chapter_ids"):
			quote.chapter_ids = masters.chapter_ids
		quote.visual_style = masters.get("visual_style", "")
		quote.style_reference = masters.get("style_reference", {})
		var kind := str(locations[0]).get_slice(".", 0)
		var label: String = {"cg": "生成剧情 CG", "item": "生成信物插图"}.get(kind, "生成背景")
		tasks.append(["illustrations", {"locations":locations, "quote":quote}, label])
	var made := 0
	var error := ""
	var receipts := []
	for task in tasks:
		if serial != _project_selection_serial:
			return
		_set_job_busy(true)
		activity.start(task[2] + "…")
		var res: Dictionary = await daemon.request_json("POST", "/api/studio/projects/%s/assets/%s" % [pid.uri_encode(), task[0]], task[1], 30.0)
		var status := int(res.get("_status", 0))
		if status != 202:
			_set_job_busy(false)
			error = _friendly_submit_error(status, res)
			break
		var job := await _poll_job(str(res.job_id), task[2])
		if serial != _project_selection_serial:
			return
		receipts.append(job.get("summary", {}).get("receipt", {}))
		if job.get("status") != "succeeded":
			error = str(job.get("error", "已停止生成"))
			break
		var report: Dictionary = job.summary.get("asset_report", job.summary)
		made += report.get("generated", report.get("candidates", [])).size()
		if not report.failed.is_empty():
			error = str(report.failed[0].error)
			break
	if made:
		_invalidate_character_portraits()
		_invalidate_pages(["overview", "chapters", "assets", "characters"])
		if not await _apply_assets(pid, "all" if batches else "portrait"):
			return
	var result := "已生成并应用 %d 张素材" % made if error.is_empty() else "已生成 %d 张，后续任务停止：%s" % [made, error]
	activity.finish(result + ArtPlan.receipt_text(receipts), error.is_empty())


func _open_project_settings() -> void:
	var pid := current_project_id()
	if pid.is_empty() or _job_busy or daemon == null or not daemon.is_ready:
		return
	var url := "/api/studio/projects/%s/import-settings" % pid.uri_encode()
	overview_page.project_settings.disabled = true
	var settings: Dictionary = await daemon.request_json("GET", url)
	overview_page.project_settings.disabled = _job_busy
	if current_project_id() != pid or _job_busy or not overview_page.is_visible_in_tree():
		return
	if settings.get("_status") != 200:
		activity.finish(str(settings.get("error", "读取作品设置失败")), false)
		return
	var dialog := ImportDialogScript.new(settings)
	import_dialog.get_parent().add_child(dialog)
	dialog.closed.connect(dialog.queue_free)
	dialog.submitted.connect(func(changes: Dictionary) -> void:
		if changes.is_empty():
			dialog.close()
			return
		if current_project_id() != pid or _job_busy:
			dialog.set_error("作品或任务已变化，请稍后重新打开设置。")
			return
		dialog.set_importing(true)
		var result: Dictionary = await daemon.request_json("POST", url, changes)
		dialog.set_importing(false)
		if result.get("_status") != 200:
			dialog.set_error(str(result.get("error", "保存作品设置失败")))
			return
		dialog.close()
		if current_project_id() == pid:
			_set_current_project(result)
			_invalidate_pages()
			await refresh_projects()
			if result.project_id != pid:
				project_imported.emit(result.project_id)
			activity.finish("已新建作品，原作品仍在书架" if result.project_id != pid else "已保存作品设置")
	)
	dialog.open_modal()


func _on_save_story_brief(brief: String) -> void:
	var pid: String = current_project_id()
	if pid == "" or daemon == null or not daemon.is_ready:
		return
	overview_page.set_story_brief_saving(true, "正在保存…")
	var path: String = "/api/studio/projects/" + pid + "/work"
	var result: Dictionary = await daemon.request_json("PUT", path, {"story_brief": brief})
	if pid != current_project_id():
		return
	if int(result.get("_status", 0)) == 200:
		overview_page.set_story_brief(result.get("story_brief"))
		overview_page.set_story_brief_saving(false, "已保存")
		if _page_requests.has("overview"):
			_load_page_data("overview", null, true)
	else:
		overview_page.set_story_brief_saving(false, "保存失败")


func _overview_status(ch: Dictionary, assets: Dictionary, playable: bool) -> Dictionary:
	var character_count: int = int(_current_project.get("characters_count", 0))
	var cast_status: String = "尚未识别角色"
	if character_count > 0:
		cast_status = "已识别 %d 位角色" % character_count
	elif bool(ch.get("has_preview", false)):
		cast_status = "可查看已生成章节的角色"
	var scene_count: int = int(_current_project.get("scenes_count", 0))
	var coverage: Dictionary = assets.get("coverage", {})
	return {
		"chapters": "已生成 %d / %d 章" % [ch.get("done", 0), ch.get("total", 0)] if ch.has("total") else "暂无法读取进度",
		"characters": cast_status,
		"stage": "已编排 %d 幕场景" % scene_count if scene_count > 0 else "尚未生成场次",
		"portrait": _asset_progress(coverage, ["portrait"], playable, int(assets.get("_status", 0))),
		"background": _asset_progress(coverage, ["background"], playable, int(assets.get("_status", 0))),
		"music": _asset_progress(coverage, ["bgm", "ambient", "sfx"], playable, int(assets.get("_status", 0))),
		"fx": "内置 %d 种 · 可直接使用" % EffectManager.CATALOG.size(),
		"voice": "为台词绑定录音" if playable else "待生成剧情",
	}


static func _asset_progress(coverage: Dictionary, kinds: Array, playable: bool, status: int) -> String:
	if not playable:
		return "待生成素材需求"
	if status == -1:
		return "正在读取进度…"
	if status != 200:
		return "暂无法读取进度"
	var total: int = 0
	var real: int = 0
	var fallback := 0
	for kind in kinds:
		var count: Dictionary = coverage.get(kind, {})
		total += int(count.get("total", 0))
		real += int(count.get("real", 0))
		fallback += int(count.get("fallback", 0))
	if fallback:
		return "已覆盖 %d / %d · %d 项替代" % [real, total, fallback]
	return "已覆盖 %d / %d 项" % [real, total] if total > 0 else "暂无素材需求"


func _plan_rows(work: Dictionary) -> Array:
	var privacy: Dictionary = work.get("privacy", {}) if typeof(work.get("privacy")) == TYPE_DICTIONARY else {}
	var tier: Variant = work.get("quality_tier", null)
	var tier_cn: String = {"fast": "快速", "fine": "精细"}.get(str(tier), "均衡")
	var rows := [
		["档位", tier_cn],
		["隐私", "仅本地" if bool(privacy.get("local_only", false)) else "按全局设置"],
	]
	if plan_page != null:
		var preset: Variant = work.get("asset_plan", {}).get("preset")
		rows.push_front(["预设", _preset_names.get(preset, "未安装") if preset else "自定义"])
	return rows


func _ensure_packs_view() -> void:
	if packs_view != null:
		return
	packs_view = PacksViewScript.new()
	packs_view.visible = false
	packs_view.back_requested.connect(func() -> void: packs_back_requested.emit())
	packs_view.refresh_requested.connect(refresh_packs)
	packs_view.map_toggled.connect(func(on: bool) -> void: plugin_host.set_addon_enabled("exploration_map", on))
	packs_view.theme_selected.connect(_on_pack_theme_selected)
	packs_view.fx_toggled.connect(_on_pack_fx_toggled)
	add_child(packs_view)
	packs_view.refresh_theme()


func open_packs_view(kind: String = "theme", for_project := false) -> void:
	_ensure_packs_view()
	_packs_project_id = current_project_id() if for_project else ""
	packs_view.set_packs({}, not _packs_project_id.is_empty())
	packs_view.select_kind(kind)
	packs_view.visible = true
	await refresh_packs()


func close_packs_view() -> void:
	if packs_view != null:
		packs_view.visible = false


func refresh_packs() -> void:
	if daemon == null or not daemon.is_ready or packs_view == null:
		return
	var pid := _packs_project_id
	var path: String = "/api/studio/packs" + (("?project_id=" + pid.uri_encode()) if pid != "" else "")
	var res: Dictionary = await daemon.request_json("GET", path)
	if pid != _packs_project_id:
		return
	if int(res.get("_status", 0)) == 200:
		var tools: Array = res.get("tools", [])
		res["tools"] = []
		for tool in tools:
			if tool.get("id") == "exploration_map" and tool.get("tool_kind") == "addon":
				tool["valid"] = tool.get("valid", false) and plugin_host != null and plugin_host.loaded_addons.has("exploration_map")
				tool["in_plan"] = tool["valid"] and not plugin_host.disabled_addons.has("exploration_map")
				res["tools"] = [tool]
				break
		packs_view.set_packs(res, pid != "")


func _post_pack_plan(suffix: String, body: Dictionary) -> void:
	var pid: String = current_project_id()
	if pid == "" or daemon == null or not daemon.is_ready:
		return
	plan_page.set_busy(true)
	var res: Dictionary = await daemon.request_json("POST", "/api/studio/projects/%s/assets/%s" % [pid.uri_encode(), suffix], body)
	if res.get("_status") == 200:
		_library_cache.erase(pid)
		_clear_library_items()
	if pid != current_project_id():
		return
	plan_page.set_busy(false)
	if res.get("_status") == 200:
		_invalidate_pages(["overview", "assets", "plan"], false)
		await _load_page_data("plan")
	if pid == current_project_id() and _loaded_pages.has("plan"):
		plan_page.show_result(res)


func _on_pack_fx_toggled(pack_id: String, enabled: bool) -> void:
	var pid := _packs_project_id
	if pid.is_empty() or pid != current_project_id():
		return
	var chosen: Array = packs_view._packs.active.fx.duplicate()
	chosen.erase(pack_id)
	if enabled:
		chosen.append(pack_id)
	var res: Dictionary = await daemon.request_json("POST", "/api/studio/projects/%s/assets/packs" % pid.uri_encode(), {"fx": chosen})
	if pid == current_project_id() and res.get("_status") == 200:
		_invalidate_pages(["plan"], false)
	await refresh_packs()
	if pid == _packs_project_id:
		packs_view.show_result(res)


func _on_pack_theme_selected(theme_id: String) -> void:
	var idx: int = _theme_ids.find(theme_id)
	if idx >= 0 and theme_selector != null:
		theme_selector.select(idx)
	apply_theme_by_id(theme_id)
	if daemon != null and daemon.is_ready:
		await daemon.request_json("PUT", "/api/studio/settings", {"active_theme": theme_id})
	await refresh_packs()


func _ensure_library_view() -> void:
	if library_view != null:
		return
	library_view = LibraryViewScript.new()
	library_view.visible = false
	library_view.back_requested.connect(func() -> void: library_back_requested.emit())
	library_view.refresh_requested.connect(refresh_libraries)
	library_view.browse_requested.connect(_open_library_picker)
	library_view.import_preview_requested.connect(_on_library_preview)
	library_view.import_confirmed.connect(_on_library_import)
	library_view.enabled_toggled.connect(_on_library_enabled)
	library_view.plan_toggled.connect(_on_library_plan_toggled)
	library_view.batch_requested.connect(_on_library_batch)
	library_view.remove_requested.connect(_on_library_remove)
	add_child(library_view)
	library_view.refresh_theme()


func open_library_view(for_project := false) -> void:
	_ensure_library_view()
	var pid := current_project_id() if for_project else ""
	library_view.set_back_target("返回工坊" if for_project else "大厅", "arrow-left" if for_project else "home")
	var filtered: bool = library_view.reset_filters()
	if filtered or pid != _library_project_id or not _library_cache.has(pid):
		library_view.set_libraries(_library_cache.get(pid, {}), not pid.is_empty())
	_library_project_id = pid
	library_view.show()
	await refresh_libraries(true)


func close_library_view() -> void:
	_library_refresh_serial += 1
	if library_view != null:
		library_view.hide()


func _clear_library_items() -> void:
	_library_pages.clear()
	_library_previews.clear()


func _cache_library_result(cache: Dictionary, key: String, result: Variant, limit: int) -> void:
	cache[key] = result
	if cache.size() > limit:
		cache.erase(cache.keys().front())


func refresh_libraries(opening := false) -> void:
	if library_view == null:
		return
	_library_refresh_serial += 1
	var serial := _library_refresh_serial
	var pid := _library_project_id
	if not opening:
		_clear_library_items()
	library_view.set_loading(true)
	if _engine_connecting:
		return
	var path: String = "/api/studio/libraries" + (("?project_id=" + pid.uri_encode()) if pid != "" else "")
	var res: Dictionary = {}
	if daemon != null and daemon.is_ready:
		res = await daemon.request_json("GET", path, null, 30.0)
	if serial != _library_refresh_serial:
		return
	var success: bool = res.get("_status") == 200 and res.get("libraries") is Array
	if success and (_library_cache.get(pid) != res or library_view._saving):
		_clear_library_items()
		_cache_library_result(_library_cache, pid, res, 4)
		library_view.set_libraries(res, not pid.is_empty())
	library_view.set_loading(false, not success)


func _on_library_preview(source_dir: String) -> void:
	_ensure_library_view()
	_library_preview_serial += 1
	var serial: int = _library_preview_serial
	library_view.set_source(source_dir)
	var res: Dictionary = await daemon.request_json("POST", "/api/studio/libraries/preview", {"source_dir": source_dir})
	if serial == _library_preview_serial:
		library_view.set_preview(res, source_dir)


func _on_library_import(payload: Dictionary) -> void:
	_ensure_library_view()
	if library_view._import_pending:
		return
	library_view.set_import_pending(true)
	var res: Dictionary = await daemon.request_json("POST", "/api/studio/libraries/import", payload)
	library_view.set_import_pending(false)
	if int(res.get("_status", 0)) == 201:
		_library_cache.clear()
		_invalidate_pages(["assets", "plan"], false)
		library_view.close_import()
		library_view._source.select(0)
		library_view._change_filter(str(payload.get("kind", "all")))
		await refresh_libraries()
	else:
		library_view.set_import_error("导入失败：" + str(res.get("error", res)))


func _on_library_enabled(library_id: String, enabled: bool) -> void:
	await _on_library_batch([library_id], enabled)


func _on_library_plan_toggled(library_id: String, in_plan: bool) -> void:
	if not _library_project_id.is_empty():
		await _on_library_batch([library_id], in_plan)


func _on_library_batch(ids: Array, enabled: bool) -> void:
	var pid := _library_project_id
	if ids.is_empty() or library_view == null or library_view._saving:
		return
	if not pid.is_empty() and pid != current_project_id():
		return
	var path := "/api/studio/libraries/enabled"
	var body := {"libraries": ids, "enabled": enabled}
	if not pid.is_empty():
		path = "/api/studio/projects/%s/assets/libraries" % pid.uri_encode()
		var chosen: Array = library_view.plan_libraries.duplicate()
		for id in ids:
			if enabled and id not in chosen:
				chosen.append(id)
			elif not enabled:
				chosen.erase(id)
		body = {"libraries": chosen}
	library_view.set_saving(true)
	var res: Dictionary = await daemon.request_json("POST", path, body)
	var success := int(res.get("_status", 0)) == 200
	if success:
		if pid.is_empty():
			_library_cache.clear()
		else:
			_library_cache.erase(pid)
		_invalidate_pages(["assets", "plan"] if pid.is_empty() else ["overview", "assets", "plan"], false)
	await refresh_libraries()
	library_view.set_saving(false)
	if not success and pid == _library_project_id:
		library_view._status.text = "更新素材库失败，" + str(res.get("error", "请刷新后重试"))
		library_view._status.show()


func _on_library_remove(library_id: String) -> void:
	var res: Dictionary = await daemon.request_json("DELETE", "/api/studio/libraries/" + library_id.uri_encode())
	if int(res.get("_status", 0)) == 200:
		_library_cache.clear()
		_invalidate_pages(["assets", "plan"], false)
	await refresh_libraries()


func _open_library_picker(scope: Dictionary) -> void:
	var pid: String = current_project_id()
	if (pid == "" and not scope.has("library") and not scope.has("tag")) or daemon == null or not daemon.is_ready:
		return
	var picker: LibraryPicker = LibraryPicker.new(scope)
	var path: String
	if picker.browsing:
		path = "/api/studio/libraries/"
		if scope.has("library"):
			path += str(scope.library).uri_encode() + "/"
		library_view.add_child(picker)
		library_view.visibility_changed.connect(picker.close, CONNECT_ONE_SHOT)
	else:
		path = "/api/studio/projects/%s/assets/" % pid.uri_encode()
		var overlay := CanvasLayer.new()
		overlay.layer = 95
		_asset_picker_layer = overlay
		add_child(overlay)
		overlay.add_child(picker)
		picker.closed.connect(overlay.queue_free)
		picker.apply_requested.connect(_apply_library_item.bind(picker, path, pid))
	picker.restore_focus_on_close(get_viewport().gui_get_focus_owner())
	picker.page_requested.connect(_load_library_picker_page.bind(picker, path))
	picker.preview_requested.connect(_preview_library_item.bind(picker, path))
	picker.start()


func _load_library_picker_page(query: String, offset: int, picker: LibraryPicker, path: String) -> void:
	var revision: int = picker.revision
	var route := "items?"
	if picker.scope.has("tag"):
		route += "tag=%s&" % str(picker.scope.tag).uri_encode()
		for id in picker.scope.libraries:
			route += "library=%s&" % str(id).uri_encode()
	elif not picker.browsing:
		route = "voice-lines?" if picker.choosing_line() else "library-items?kind=%s&" % str(picker.scope.kind).uri_encode()
	var url := path + route + "q=%s&offset=%d" % [query.uri_encode(), offset]
	if _library_pages.has(url):
		picker.set_page(_library_pages[url])
		return
	var result: Dictionary = await daemon.request_json("GET", url, null, 30.0)
	if is_instance_valid(picker) and picker.revision == revision:
		if not picker.choosing_line() and result.get("_status") == 200 and result.get("items") is Array:
			_cache_library_result(_library_pages, url, result, 12)
		picker.set_page(result)


func _preview_library_item(item: Dictionary, revision: int, picker: LibraryPicker, path: String) -> void:
	var file: String = str(item["file"])
	var route := "preview?" if picker.browsing else "library-preview?library=%s&" % str(item.library).uri_encode()
	if picker.scope.has("tag"):
		route = str(item.library).uri_encode() + "/" + route
	var url := path + route + "file=" + file.uri_encode()
	if _library_previews.has(url):
		var cached: Resource = _library_previews[url]
		picker.set_preview(cached as Texture2D, cached as AudioStream)
		return
	var media: Resource
	var bytes := int(item.size)
	if file.get_extension().to_lower() in ["png", "jpg", "jpeg", "webp"]:
		media = await daemon.request_texture(url, true)
		if media != null:
			bytes = media.get_width() * media.get_height() * 4
	else:
		media = await daemon.request_audio(url, file.get_extension())
	if is_instance_valid(picker) and picker.revision == revision:
		if media != null and bytes <= 16 * 1024 * 1024:
			_cache_library_result(_library_previews, url, media, 4)
		picker.set_preview(media as Texture2D, media as AudioStream)


func _apply_library_item(item: Dictionary, picker: LibraryPicker, path: String, pid: String) -> void:
	if pid != current_project_id():
		picker.close()
		return
	if picker.choosing_line():
		picker.close()
		_open_library_picker({"kind": "voice", "target": item["target"], "title": str(item["text"])})
		return
	if _polling_job_id != "" or _portrait_apply_pending:
		picker.show_apply_status("请等当前任务结束后再应用", false)
		return
	var payload: Dictionary = picker.scope.duplicate()
	payload.merge({"library": item["library"], "file": item["file"]})
	picker.show_apply_status("正在应用…", true)
	var result: Dictionary = await daemon.request_json("POST", path + "library-select", payload)
	if int(result.get("_status", 0)) != 200:
		if is_instance_valid(picker):
			picker.show_apply_status(str(result.get("error", "应用失败")), false)
		return
	if is_instance_valid(picker):
		picker.close()
	if pid != current_project_id():
		return
	if bool(result.get("rebuild", false)):
		var scope := str(payload.kind)
		if scope in ["bgm", "ambient", "sfx"]:
			scope = "music"
		await _apply_assets(pid, scope, str(payload.get("character", payload.get("target", ""))))
	else:
		_invalidate_pages(["assets"], false)
		activity.finish("录音已绑定，重新打开 Godot 舞台后生效", true)


func _open_exploration_window(candidate: Dictionary, characters: Array) -> void:
	var pid: String = current_project_id()
	if pid == "" or daemon == null or not daemon.is_ready:
		return
	var path: String = "/api/studio/projects/%s/exploration-map" % pid.uri_encode()
	var data: Dictionary = await daemon.request_json("GET", path)
	if pid != current_project_id():
		return
	if int(data.get("_status", 0)) != 200:
		activity.finish(str(data.get("error", "读取地图地点失败")), false)
		return
	var available: Array = candidate.get("character_ids", [])
	var cast: Array = characters.filter(func(row: Dictionary) -> bool:
		return row["id"] in available
	)
	var editor := ExplorationWindowEditor.new(candidate, data.get("story_locations", data.get("catalog", [])), cast)
	assets_page.modal_layer.add_child(editor)
	editor.closed.connect(editor.queue_free)
	editor.save_requested.connect(_save_exploration_window.bind(editor, pid, path))
	editor.open()


func _save_exploration_window(payload: Dictionary, editor: Control, pid: String, path: String) -> void:
	if _background_job_pending or _portrait_apply_pending or not _polling_job_id.is_empty():
		editor.set_status("请等待当前任务完成")
		return
	editor.set_status("正在保存探索入口…", true)
	var result: Dictionary = await daemon.request_json("POST", path + "/window", payload)
	if not is_instance_valid(editor) or pid != current_project_id():
		return
	if int(result.get("_status", 0)) != 200:
		editor.set_status(str(result.get("error", "探索入口保存失败")))
		return
	var task: Dictionary = await daemon.request_json("POST", "/api/studio/projects/%s/jobs" % pid.uri_encode(), {"kind": "apply_exploration", "offline": true})
	var success := false
	if int(task.get("_status", 0)) == 202:
		activity.start("正在应用探索入口…")
		var job := await _poll_job(str(task.job_id), "应用探索入口")
		success = job.get("status") == "succeeded" and bool(job.get("summary", {}).get("validation_ok"))
		if success and pid == current_project_id():
			_invalidate_pages()
			await refresh_current_page()
	if is_instance_valid(editor) and pid == current_project_id():
		if success:
			editor.close()
		else:
			editor.set_status("探索配置已保存，故事包重建失败。可重试应用。")


func _bind_exploration_map(editor: ExplorationMapInspector) -> void:
	var path: String = _exploration_map_path(editor.project_id)
	editor.generate_requested.connect(_generate_exploration_map.bind(editor, path))
	editor.preview_requested.connect(func(candidate: String) -> void:
		_refresh_exploration_map(editor, path, candidate)
	)
	editor.area_requested.connect(func(area: String) -> void:
		_refresh_exploration_map(editor, path, "", area)
	)
	editor.new_area_requested.connect(_open_new_map_area.bind(editor, path))
	editor.organizer_opened.connect(assets_page.modal_layer.add_child)
	editor.organize_requested.connect(_organize_exploration_map.bind(editor, path))
	editor.style_reference_preview_requested.connect(_load_style_reference_preview)
	editor.image_requested.connect(_open_inspector_portrait_image)
	editor.apply_requested.connect(_apply_exploration_map.bind(editor, path))
	await _refresh_exploration_map(editor, path)


func _organize_exploration_map(params: Dictionary, editor: ExplorationMapInspector, path: String) -> void:
	editor.set_status("正在整理地图…", true)
	var result: Dictionary = await daemon.request_json("POST", path + "/organize", params)
	if not is_instance_valid(editor) or editor.project_id != current_project_id():
		return
	if int(result.get("_status", 0)) != 200:
		editor.set_status(str(result.get("error", "整理地图失败")))
		return
	await _refresh_exploration_map(editor, path, "", str(result["area"]))
	if is_instance_valid(editor) and editor.project_id == current_project_id():
		editor.set_status("地图整理已保存。点击「应用到故事包」更新游戏。")


func _exploration_map_path(project_id: String) -> String:
	return "/api/studio/projects/%s/exploration-map" % project_id.uri_encode()


func _refresh_exploration_map(editor: ExplorationMapInspector, path: String, candidate: String = "", area: String = "") -> void:
	if daemon == null or not daemon.is_ready:
		editor.set_status("本地引擎未连接。")
		return
	editor.set_status("正在载入探索地图…", true)
	var area_id: String = editor.selected_area() if area.is_empty() else area
	var query := "?area=" + area_id.uri_encode() if area_id != "root" else ""
	if not candidate.is_empty():
		query += ("?" if query.is_empty() else "&") + "candidate=" + candidate.uri_encode()
	var data: Dictionary = await daemon.request_json("GET", path + query)
	if not is_instance_valid(editor) or editor.project_id != current_project_id():
		return
	if int(data.get("_status", 0)) != 200:
		editor.set_status(str(data.get("error", "读取探索地图失败")))
		return
	var art: Texture2D
	if data.get("has_image", false):
		art = await daemon.request_texture(path + "/preview" + query, true, true)
		if not is_instance_valid(editor) or editor.project_id != current_project_id():
			return
	editor.show_map(data, art)
	if data.get("has_image", false) and art == null:
		editor.set_status("地图图片读取失败或完全透明，请重新生成该候选。")


func _open_new_map_area(parent: String, locations: Array, can_move_artwork: bool, editor: ExplorationMapInspector, path: String) -> void:
	var dialog := UIModal.new("新建子地图", "将当前勾选的地点归入这个区域。", "map", Vector2(540, 330))
	assets_page.modal_layer.add_child(dialog)
	dialog.closed.connect(dialog.queue_free)
	var title := LineEdit.new()
	title.placeholder_text = "区域名称"
	title.max_length = 80
	UIInputStyle.apply(title)
	dialog.body.add_child(title)
	var reuse := CheckBox.new()
	reuse.text = "把当前底图和落点移入子地图"
	reuse.visible = can_move_artwork
	UIInputStyle.apply(reuse)
	dialog.body.add_child(reuse)
	var status := UITheme.label("", "text_muted", "font_size_hud")
	status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	dialog.body.add_child(status)
	var create := dialog.add_footer_button("创建子地图", "primary", "check")
	create.disabled = true
	title.text_changed.connect(func(value: String) -> void:
		create.disabled = value.strip_edges().is_empty()
	)
	create.pressed.connect(func() -> void:
		_create_map_area(editor, path, dialog, create, title, status, {
			"parent_id": parent, "name": title.text.strip_edges(),
			"location_ids": locations, "reuse_artwork": can_move_artwork and reuse.button_pressed,
		})
	)
	dialog.open()
	title.grab_focus()


func _create_map_area(editor: ExplorationMapInspector, path: String, dialog: UIModal, create: UIButton, title: LineEdit, status: Label, payload: Dictionary) -> void:
	if not is_instance_valid(editor) or editor.project_id != current_project_id() or daemon == null:
		return
	title.editable = false
	create.disabled = true
	var result: Dictionary = await daemon.request_json("POST", path + "/areas", payload)
	if not is_instance_valid(dialog) or not is_instance_valid(editor) or editor.project_id != current_project_id():
		return
	if int(result.get("_status", 0)) != 200:
		status.text = str(result.get("error", "创建地图区域失败"))
		title.editable = true
		create.disabled = false
		return
	dialog.close()
	await _refresh_exploration_map(editor, path, "", str(result["area"]))


func _generate_exploration_map(params: Dictionary, editor: ExplorationMapInspector, path: String) -> void:
	if _background_job_pending or _portrait_apply_pending or not _polling_job_id.is_empty():
		editor.set_status("请等待当前素材任务完成")
		return
	_background_job_pending = true
	editor.set_status("正在提交地图底图生成…", true)
	var data: Dictionary = await daemon.request_json("POST", path + "/generate", params)
	var status: int = int(data.get("_status", 0))
	var preview: String = ""
	var message: String = _friendly_submit_error(status, data)
	var receipt := ""
	if status == 202:
		var job: Dictionary = await _wait_background_job(str(data["job_id"]), func(stage: String, _progress: float, _pending: bool, elapsed: float) -> void:
			if is_instance_valid(editor):
				editor.set_status("%s · 已用时 %.0f 秒" % [stage, elapsed], true)
		)
		message = "" if job.get("status") == "succeeded" else str(job.get("error", "地图生成失败"))
		receipt = _image_receipt(job)
		var candidates: Array = job.get("summary", {}).get("candidates", [])
		if not candidates.is_empty():
			preview = str(candidates[0]["id"])
	_background_job_pending = false
	if is_instance_valid(editor) and editor.project_id == current_project_id():
		if message.is_empty():
			await _refresh_exploration_map(editor, path, preview)
			if is_instance_valid(editor) and not receipt.is_empty():
				editor.set_status("地图底图已生成" + receipt)
		else:
			editor.set_status(message + receipt)


func _apply_exploration_map(sha256: String, positions: Dictionary, candidate: String, editor: ExplorationMapInspector, path: String) -> void:
	if _background_job_pending or _portrait_apply_pending or not _polling_job_id.is_empty():
		editor.set_status("请等待当前素材任务完成")
		return
	var pid: String = editor.project_id
	editor.set_status("正在保存标记并应用地图…", true)
	if not sha256.is_empty():
		var result: Dictionary = await daemon.request_json(
			"POST", path + "/layout",
			{"area": editor.selected_area(), "sha256": sha256, "positions": positions,
			 "candidate": candidate, "replace_positions": true}
		)
		if not is_instance_valid(editor) or pid != current_project_id():
			return
		if int(result.get("_status", 0)) != 200:
			editor.set_status(str(result.get("error", "保存地图布局失败")))
			return
	var success: bool = await _apply_assets(pid, "exploration_map")
	if is_instance_valid(editor) and pid == current_project_id():
		if success:
			editor.mark_applied(sha256)
			await _refresh_exploration_map(editor, path)
		else:
			editor.set_status("应用失败，请查看素材任务状态")


func _background_url(editor: BackgroundInspector) -> String:
	return "/api/studio/projects/%s/backgrounds/%s" % [editor.project_id.uri_encode(), editor.location.uri_encode()]


func _open_background_editor(location: String, location_name: String) -> void:
	var pid: String = current_project_id()
	if pid.is_empty():
		return
	var editor := BackgroundInspector.new(pid, location, location_name)
	assets_page.modal_layer.add_child(editor)
	editor.closed.connect(editor.queue_free)
	editor.generate_requested.connect(_generate_background.bind(editor))
	editor.preview_requested.connect(_preview_background.bind(editor))
	editor.action_requested.connect(_background_action.bind(editor))
	editor.style_reference_preview_requested.connect(_load_style_reference_preview)
	editor.open()
	await _refresh_background_editor(editor)


func _refresh_background_editor(editor: BackgroundInspector, preferred: String = "") -> void:
	var data: Dictionary = await daemon.request_json("GET", _background_url(editor))
	if not is_instance_valid(editor) or editor.project_id != current_project_id():
		return
	if int(data.get("_status", 0)) == 200:
		editor.show_inventory(data, preferred)
	else:
		editor.show_load_error("读取画面失败：" + str(data.get("error", "")))


func _preview_background(candidate: String, revision: int, editor: BackgroundInspector) -> void:
	var route: String = "/preview" if candidate.is_empty() else "/candidates/" + candidate.uri_encode()
	var background: Texture2D = await daemon.request_texture(_background_url(editor) + route, true)
	if not is_instance_valid(editor) or editor.project_id != current_project_id() or not editor.is_current_preview(revision):
		return
	var portrait: Texture2D
	if background != null and not editor.preview_character.is_empty():
		portrait = await daemon.request_texture(
			"/api/studio/projects/%s/portraits/%s/preview?exact=1" % [
				editor.project_id.uri_encode(), editor.preview_character.uri_encode(),
			], true
		)
	if is_instance_valid(editor) and editor.project_id == current_project_id():
		editor.show_preview(background, portrait, revision)


func _generate_background_batch(locations: Array) -> void:
	var pid := current_project_id()
	if pid.is_empty() or locations.is_empty() or _job_busy or _background_job_pending or _portrait_apply_pending or _portrait_adoption_pending:
		return
	_background_job_pending = true
	activity.start("正在提交背景候选…")
	var res: Dictionary = await daemon.request_json(
		"POST", "/api/studio/projects/%s/backgrounds/candidates" % pid.uri_encode(), {"locations": locations}, 15.0
	)
	_background_job_pending = false
	var status := int(res.get("_status", 0))
	if status != 202:
		activity.finish(_friendly_submit_error(status, res), false)
		return
	var job := await _poll_job(str(res.job_id), "批量生成背景")
	if pid != current_project_id() or job.get("status") != "succeeded":
		return
	var failed: Array = job.summary.failed
	var message := "已生成 %d 张背景候选，请在「查看 / 生成」中选用" % job.summary.candidates.size()
	message += _image_receipt(job)
	if not failed.is_empty():
		message += " · %d 张失败（%s）" % [failed.size(), failed[0].error]
	activity.finish(message, failed.is_empty())


func _generate_background(params: Dictionary, editor: BackgroundInspector) -> void:
	if editor.project_id != current_project_id():
		return
	if _background_job_pending or _portrait_apply_pending or not _polling_job_id.is_empty():
		editor.set_status("请等待当前素材任务完成")
		return
	_background_job_pending = true
	editor.set_status("正在提交画面候选…", true)
	activity.start("正在提交画面候选…")
	var result: Dictionary = await daemon.request_json("POST", _background_url(editor) + "/candidates", params, 15.0)
	var status: int = int(result.get("_status", 0))
	var preferred: String = ""
	var message: String
	if status == 202:
		var result_job: Dictionary = await _wait_background_job(str(result["job_id"]), func(stage: String, progress: float, indeterminate: bool, elapsed: float) -> void:
			if is_instance_valid(editor):
				editor.set_status("%s · 已用时 %.0f 秒" % [stage, elapsed], true)
			activity.set_progress("生成画面候选", stage, 0.0 if indeterminate else progress, 0.0, elapsed)
		)
		if str(result_job.get("status", "")) == "succeeded":
			var summary: Dictionary = result_job.get("summary", {})
			var candidates: Array = summary.get("candidates", [])
			var failed: Array = summary.get("failed", [])
			if not candidates.is_empty():
				preferred = str(candidates.back().get("id", ""))
			message = "本轮生成 %d 张候选" % candidates.size()
			if not failed.is_empty():
				message += "，%d 张失败（%s）" % [failed.size(), str(failed[0].get("error", ""))]
		else:
			message = "生成画面失败：" + str(result_job.get("error", "任务状态暂不可用"))
		message += _image_receipt(result_job)
	else:
		message = _friendly_submit_error(status, result)
	_background_job_pending = false
	if is_instance_valid(editor) and editor.project_id == current_project_id():
		_invalidate_pages(["plan"], false)
		if not preferred.is_empty():
			await _refresh_background_editor(editor, preferred)
		if is_instance_valid(editor):
			editor.set_status(message)
	activity.finish(message, not preferred.is_empty())


func _background_action(action: String, candidate: String, editor: BackgroundInspector) -> void:
	var pid: String = editor.project_id
	if pid != current_project_id() or _background_job_pending:
		return
	editor.set_status("正在处理…", true)
	var success: bool
	var message: String
	if action == "apply":
		success = await _apply_assets(pid, "cg" if editor.location.begins_with("cg.") else "background", editor.location)
		message = "画面已应用到故事包" if success else "应用失败，请查看任务状态"
	else:
		var path: String = _background_url(editor)
		var result: Dictionary
		if action == "delete":
			result = await daemon.request_json("DELETE", path + "/candidates/" + candidate.uri_encode())
		else:
			result = await daemon.request_json("POST", path + "/" + action, {"candidate_id": candidate})
		success = int(result.get("_status", 0)) == 200
		var messages: Dictionary = {"delete": "已删除候选", "adopt": "已选用画面，可应用到故事包"}
		message = str(messages.get(action, "")) if success else str(result.get("error", "操作失败"))
	if pid != current_project_id():
		return
	if success and action != "apply":
		await _refresh_assets()
	if is_instance_valid(editor):
		if success:
			await _refresh_background_editor(editor)
		if is_instance_valid(editor):
			editor.set_status(message)


func _refresh_assets() -> bool:
	var pid: String = current_project_id()
	assets_page.set_project(pid)
	var existing_map: ExplorationMapInspector = assets_page.exploration_map_workspace()
	_assets_refresh_serial += 1
	var serial: int = _assets_refresh_serial
	if pid == "" or daemon == null or not daemon.is_ready:
		assets_page.finish_loading()
		return false
	var portraits_ok: bool = await _refresh_portrait_inventory(pid)
	if serial != _assets_refresh_serial:
		return false
	assets_page.finish_loading("portrait")
	var coverage_ok: bool = await _refresh_asset_coverage(pid)
	if serial != _assets_refresh_serial:
		return false
	assets_page.finish_loading("coverage")
	var base: String = "/api/studio/projects/" + pid
	var media: Dictionary = await daemon.request_json("GET", base + "/media")
	if serial != _assets_refresh_serial:
		return false
	var media_ok: bool = int(media.get("_status", 0)) == 200
	if media_ok:
		assets_page.set_media(media)
	assets_page.finish_loading("media")
	if coverage_ok and is_instance_valid(existing_map) and existing_map == assets_page.exploration_map_workspace():
		if existing_map.can_refresh():
			await _refresh_exploration_map(existing_map, _exploration_map_path(pid), existing_map.selected_candidate())
	return serial == _assets_refresh_serial and portraits_ok and coverage_ok and media_ok


func _refresh_asset_coverage(pid: String) -> bool:
	var serial: int = _assets_refresh_serial
	var cov: Dictionary = await daemon.request_json("GET", "/api/studio/projects/%s/assets" % pid)
	if serial == _assets_refresh_serial and pid == current_project_id() and int(cov.get("_status", 0)) == 200:
		assets_page.set_coverage(cov)
		return true
	return false


func _refresh_portrait_inventory(pid: String) -> bool:
	var serial: int = _assets_refresh_serial
	var res: Dictionary = await daemon.request_json("GET", "/api/studio/projects/%s/portraits" % pid)
	if serial != _assets_refresh_serial or pid != current_project_id():
		return false
	if int(res.get("_status", 0)) != 200:
		activity.finish("立绘清单读取失败：" + str(res.get("error", "")), false)
		return false
	assets_page.set_portraits(res)
	var scope: Dictionary = assets_page.current_scope()
	_load_portrait_scope(str(scope["character"]), str(scope["variant"]))
	return true


func _load_portrait_scope(character: String, variant: String) -> void:
	_portrait_load_serial += 1
	var serial: int = _portrait_load_serial
	var pid: String = current_project_id()
	if pid == "" or character == "":
		return
	var scope: Dictionary = assets_page.current_scope()
	var cells: Array = scope["grid"].duplicate()
	cells.sort_custom(func(a: Dictionary, b: Dictionary) -> bool:
		return str(a.get("expression")) == "neutral" and str(b.get("expression")) != "neutral"
	)
	for cell in cells:
		if serial != _portrait_load_serial or pid != current_project_id():
			return
		var expr: String = str(cell.get("expression", ""))
		var key: String = "%s/%s/%s/%s" % [pid, character, variant, expr]
		var version: String = str(cell.get("image_version", ""))
		if not bool(cell.get("has_image", false)):
			_portrait_versions.erase(key)
			assets_page.set_preview_image(character, variant, expr, null)
			continue
		if _portrait_versions.get(key) == version and assets_page.has_preview_image(character, variant, expr):
			continue
		var url: String = "/api/studio/projects/%s/portraits/%s/preview?variant=%s&expression=%s&exact=1" % [
			pid, character.uri_encode(), variant.uri_encode(), expr.uri_encode()
		]
		var tex: Texture2D = await daemon.request_texture(url, true)
		if serial != _portrait_load_serial or pid != current_project_id():
			return
		if tex != null:
			_portrait_versions[key] = version
		assets_page.set_preview_image(character, variant, expr, tex)


func _load_portrait_candidate(character: String, candidate_id: String, select_after_load: bool = false) -> bool:
	var pid: String = current_project_id()
	var inspector: Control = assets_page.inspector_modal
	var key: String = "%s/%s/%s" % [pid, character, candidate_id]
	if select_after_load:
		_portrait_selection_serial += 1
	var serial: int = _portrait_selection_serial
	if _candidate_loads.has(key) and not select_after_load:
		return false
	_candidate_loads[key] = true
	var tex: Texture2D = await daemon.request_texture(
		"/api/studio/projects/%s/portraits/%s/candidates/%s" % [pid, character.uri_encode(), candidate_id.uri_encode()]
	)
	_candidate_loads.erase(key)
	if pid != current_project_id():
		return false
	var select_image: bool = select_after_load and serial == _portrait_selection_serial and is_instance_valid(inspector) and inspector == assets_page.inspector_modal
	assets_page.set_candidate_image(character, candidate_id, tex, select_image)
	if select_image and tex == null:
		assets_page.set_inspector_busy(false, "候选图片加载失败，可再次点击重试")
	return tex != null


func _on_enable_debug_image_backend() -> void:
	if daemon == null or not daemon.is_ready:
		return
	var res: Dictionary = await daemon.request_json("PUT", "/api/studio/settings", {"backends": {"image": "debug_placeholder"}})
	if int(res.get("_status", 0)) == 200:
		activity.finish("已启用内置调试立绘后端，可直接生成候选与补齐表情")
		await _load_page_data("assets", null, true)


func _on_char_portrait_preview_requested(cid: String, expr: String) -> void:
	var pid: String = current_project_id()
	if pid == "" or cid == "" or daemon == null or not daemon.is_ready:
		return
	var serial: int = _character_refresh_serial
	var revision: int = int(_character_portrait_revisions.get(cid, 0))
	var global_revision: int = int(_character_portrait_revisions.get("", 0))
	var tex: Texture2D = await daemon.request_texture(
		"/api/studio/projects/%s/portraits/%s/preview?expression=%s" % [pid, cid.uri_encode(), expr.uri_encode()]
	)
	if (
		serial == _character_refresh_serial
		and pid == current_project_id()
		and revision == int(_character_portrait_revisions.get(cid, 0))
		and global_revision == int(_character_portrait_revisions.get("", 0))
	):
		char_panel.set_portrait_preview(cid, expr, tex)


func _invalidate_character_portraits(character: String = "") -> void:
	_character_portrait_revisions[character] = int(_character_portrait_revisions.get(character, 0)) + 1
	if character.is_empty():
		char_panel.invalidate_portrait_previews()
		if char_panel.is_visible_in_tree() and _loaded_pages.has("characters"):
			char_panel.refresh_selected_portrait()
	else:
		char_panel.invalidate_character_portraits(character)


func _open_outfits(cid: String, variant: String, anchor: String) -> void:
	var pid := current_project_id()
	if pid.is_empty() or daemon == null or cid.is_empty():
		return
	var dialog := preload("res://scripts/workshop/outfit_dialog.gd").new(variant, anchor)
	var path := "/api/studio/projects/%s/portraits" % pid.uri_encode()
	var person := path + "/" + cid.uri_encode()
	import_dialog.get_parent().add_child(dialog)
	dialog.restore_focus_on_close(get_viewport().gui_get_focus_owner())
	dialog.preview_requested.connect(func(vid: String, image: TextureRect) -> void:
		var tex: Texture2D = await daemon.request_texture(person + "/preview?exact=1&variant=" + vid.uri_encode(), true)
		if is_instance_valid(image):
			image.texture = tex
	)
	dialog.submitted.connect(func(change: Dictionary) -> void:
		var result: Dictionary = await daemon.request_json("POST", person + "/outfits", change, 90.0)
		if pid != current_project_id():
			return
		if result.get("_status") != 200:
			if is_instance_valid(dialog):
				dialog.set_busy(false, str(result.get("error", "保存失败，请重新打开后重试")))
			return
		_invalidate_pages(["overview", "stage", "assets"], false)
		if not is_instance_valid(dialog) or not dialog.is_open():
			await refresh_current_page()
			return
		dialog.saved = true
		if change.op == "assign":
			dialog.close()
		else:
			await _load_outfits(dialog, path, cid, result.variant)
	)
	dialog.closed.connect(func() -> void:
		var edit := dialog.edited
		var refresh := dialog.saved
		var vid := dialog.selected
		dialog.queue_free()
		if pid != current_project_id():
			return
		if edit:
			assets_page.select_subpage("portrait")
			await open_page("assets")
			if pid == current_project_id() and _current_page == "assets":
				assets_page._select_scope(cid, vid)
				assets_page.open_inspector_for_expression("neutral")
		elif refresh and _current_page in ["stage", "assets"]:
			if _current_page == "stage":
				storyboard_panel._pending_segment_ref = storyboard_panel._cur_seg_id
			await refresh_current_page()
	)
	dialog.open()
	await _load_outfits(dialog, path, cid, variant)


func _load_outfits(dialog: Control, path: String, cid: String, variant: String) -> void:
	var res: Dictionary = await daemon.request_json("GET", path)
	if not is_instance_valid(dialog):
		return
	for c in res.get("characters", []):
		if c.id == cid:
			dialog.populate(c, variant)
			return
	dialog.set_busy(false, str(res.get("error", "找不到该角色，请先生成章节。")))


func _on_slot_portrait_requested(cid: String, expr: String, variant: String) -> void:
	var pid: String = current_project_id()
	if pid == "" or cid == "" or daemon == null or not daemon.is_ready:
		return
	var serial: int = _stage_refresh_serial
	var tex: Texture2D = await daemon.request_texture(
		"/api/studio/projects/%s/portraits/%s/preview?expression=%s&variant=%s" % [pid, cid.uri_encode(), expr.uri_encode(), variant.uri_encode()]
	)
	if serial == _stage_refresh_serial and tex != null and is_instance_valid(storyboard_panel):
		storyboard_panel.set_slot_portrait(cid, expr, tex, variant)


func _on_estimate_assets(units: int) -> void:
	var pid: String = current_project_id()
	if pid == "" or units <= 0:
		return
	var res: Dictionary = await daemon.request_json("POST", "/api/studio/projects/" + pid + "/assets/estimate", {"units": units})
	if int(res.get("_status", 0)) == 200:
		assets_page.set_estimate(res)


func _on_generate_assets(character: String, variant: String, expressions: Array, fill_gaps: bool) -> void:
	var pid: String = current_project_id()
	if pid == "" or _polling_job_id != "" or _portrait_apply_pending or _portrait_adoption_pending:
		return
	activity.start("正在提交素材生成…")
	var res: Dictionary = await daemon.request_json(
		"POST", "/api/studio/projects/" + pid + "/assets/generate",
		{"character": character, "variant": variant, "expressions": expressions, "fill_gaps": fill_gaps}, 15.0
	)
	var status: int = int(res.get("_status", 0))
	if status != 202:
		var msg: String = _friendly_submit_error(status, res)
		activity.finish(msg, false)
		assets_page.set_status(msg)
		return
	var job: Dictionary = await _poll_job(str(res.get("job_id", "")), "素材生成")
	if pid != current_project_id():
		return
	_invalidate_character_portraits(character)
	await _refresh_portrait_inventory(pid)
	var report: Dictionary = job.get("summary", {}).get("asset_report", {})
	if not report.is_empty():
		var failed: Array = report.get("failed", [])
		var message: String = "生成 %d 张 · 已有 %d 张 · 锁定 %d 张" % [
			report.get("generated", []).size(), report.get("skipped_existing", []).size(), report.get("skipped_locked", []).size()
		]
		message += _image_receipt(job)
		if not failed.is_empty():
			var first: Dictionary = failed[0]
			message += " · %d 项失败（%s：%s）" % [failed.size(), str(first.get("target", "")).get_file(), str(first.get("error", ""))]
		assets_page.set_status(message)
		activity.finish(message, failed.is_empty())
	elif str(job.get("status", "")) == "failed":
		assets_page.set_status("生成失败：" + str(job.get("error", "")) + _image_receipt(job))


func _on_save_portrait_prompt(character: String, key: String, prompt_text: String) -> void:
	var pid: String = current_project_id()
	if pid == "":
		return
	var inspector: Control = assets_page.inspector_modal
	var res: Dictionary = await daemon.request_json(
		"POST", "/api/studio/projects/%s/portraits/%s/prompt" % [pid, character],
		{"key": key, "prompt": prompt_text}
	)
	var ok: bool = int(res.get("_status", 0)) == 200
	if ok and pid == current_project_id():
		_invalidate_pages(["assets"], false)
	var message: String = "已保存描述" if ok else "保存失败：" + str(res.get("error", ""))
	activity.finish(message, ok)
	if is_instance_valid(inspector) and inspector == assets_page.inspector_modal:
		assets_page.set_inspector_busy(false, message)


func _on_make_candidates(character: String) -> void:
	await _on_make_variant_candidates_debug(character, {"variant": "default", "expression": "neutral", "count": 4})


func _on_make_variant_candidates_debug(character: String, params: Dictionary) -> void:
	var pid: String = current_project_id()
	var variant: String = str(params.get("variant", "default"))
	var expr: String = str(params.get("expression", "neutral"))
	var searching := params.has("query")
	var route := "search" if searching else "candidates"
	if pid == "" or _portrait_candidate_pending or _portrait_apply_pending:
		assets_page.notify_candidates_finished(character, variant, expr, "请等待当前素材任务完成")
		return
	_portrait_candidate_pending = true
	assets_page.update_candidate_progress(pid, character, variant, expr, 0.0, "正在提交候选任务")
	if _polling_job_id.is_empty():
		activity.start("正在提交候选任务…")
	var request: Dictionary = params.duplicate()
	request["async"] = true
	var res: Dictionary = await daemon.request_json(
		"POST", "/api/studio/projects/%s/portraits/%s/%s" % [pid.uri_encode(), character.uri_encode(), route], request, 15.0
	)
	var status: int = int(res.get("_status", 0))
	var error: String = ""
	if status == 202:
		var job: Dictionary = await _wait_background_job(str(res["job_id"]), func(stage: String, progress: float, indeterminate: bool, elapsed: float) -> void:
			assets_page.update_candidate_progress(pid, character, variant, expr, progress, "%s · 已用时 %.0f 秒" % [stage, elapsed], indeterminate)
			if _polling_job_id.is_empty():
				activity.set_progress("联网搜图" if searching else "生成立绘候选", stage, 0.0 if indeterminate else progress, 0.0, elapsed)
		)
		if str(job.get("status", "")) == "succeeded":
			res = job.get("summary", {})
		else:
			error = ("搜图失败：" if searching else "生成失败：") + str(job.get("error", "任务状态暂不可用"))
			error += _image_receipt(job)
	elif status != 200:
		error = str(res.get("error", "无法提交搜图任务")) if searching else _friendly_submit_error(status, res)
	if not error.is_empty():
		_portrait_candidate_pending = false
		assets_page.clear_candidate_progress(error)
		if _polling_job_id.is_empty():
			activity.finish(error, false)
		return

	var candidates: Array = res.get("candidates", [])
	var failed: Array = res.get("failed", [])
	var message: String = ("找到 %d 张网络候选，选用前请核实授权" if searching else "本轮生成 %d 张候选") % candidates.size()
	if candidates.any(func(item: Dictionary) -> bool: return item.get("matting_pending", false)):
		message += "，未能分离背景的候选已保留原图，选用时在本机重试抠图"
	message += ArtPlan.receipt_text([res.get("receipt", {})])
	if not failed.is_empty():
		message += "，%d 张失败（%s）" % [failed.size(), str(failed[0].get("error", ""))]
	var newest: String = ""
	if pid == current_project_id():
		assets_page.update_candidate_metadata(character, candidates)
		if not candidates.is_empty() and assets_page.inspector_matches(character, variant, expr):
			newest = str((candidates.front() if searching else candidates.back()).get("id", ""))
			if searching:
				for candidate in candidates.slice(1):
					_load_portrait_candidate(character, candidate.id)
			if not await _load_portrait_candidate(character, newest, true):
				message += " · 成图已保存，预览加载失败，可点击候选重试"
				newest = ""
	_portrait_candidate_pending = false
	assets_page.clear_candidate_progress(message)
	if pid == current_project_id():
		assets_page.notify_candidates_finished(character, variant, expr, message, newest)
	if _polling_job_id.is_empty():
		activity.finish(message, not candidates.is_empty())


func _wait_background_job(job_id: String, on_progress: Callable) -> Dictionary:
	var started: int = Time.get_ticks_msec()
	var failures: int = 0
	while true:
		var job: Dictionary = await daemon.request_json("GET", "/api/studio/jobs/" + job_id, null, 8.0)
		if int(job.get("_status", 0)) != 200:
			failures += 1
			if failures >= 5:
				return {"status": "failed", "error_type": "connection", "error": "连续无法读取任务状态，后台任务可能仍在运行"}
			on_progress.call("正在重连任务状态", 0.0, true, (Time.get_ticks_msec() - started) / 1000.0)
		else:
			failures = 0
			var status: String = str(job.get("status", ""))
			if status in ["succeeded", "failed"]:
				return job
			var progress: float = float(job.get("progress", 0.0))
			var stage: String = str(job.get("current_stage")) if job.get("current_stage") != null else ""
			if stage.is_empty():
				stage = "等待后台队列" if status == "queued" else "正在准备任务"
			var elapsed: float = (Time.get_ticks_msec() - started) / 1000.0
			on_progress.call(stage, progress, status == "queued" or progress <= 0.0 or bool(job.get("progress_indeterminate", false)), elapsed)
		await get_tree().create_timer(0.4).timeout
	return {}


func _on_save_character_stature(character: String, height_cm: int) -> void:
	var pid: String = current_project_id()
	if pid == "":
		return
	var res: Dictionary = await daemon.request_json(
		"POST", "/api/studio/projects/%s/portraits/%s/stature" % [pid, character], {"height_cm": height_cm}
	)
	if pid == current_project_id() and int(res.get("_status", 0)) == 200:
		_invalidate_pages(["assets"], false)
		activity.finish("已更新角色身高标尺：%d cm" % height_cm)


func _on_adopt_candidate(character: String, variant: String, expression: String, candidate_id: String) -> void:
	var pid: String = current_project_id()
	if pid == "" or _portrait_apply_pending or _portrait_adoption_pending:
		assets_page.notify_candidates_finished(character, variant, expression, "请等待当前素材操作完成")
		return
	_portrait_adoption_pending = true
	var res: Dictionary = await daemon.request_json(
		"POST", "/api/studio/projects/%s/portraits/%s/adopt" % [pid, character.uri_encode()],
		{"candidate_id": candidate_id, "variant": variant, "expression": expression}
	)
	_portrait_adoption_pending = false
	if pid != current_project_id():
		return
	if int(res.get("_status", 0)) == 200:
		await _show_adopted_portrait(pid, character, variant, expression)
	else:
		var message: String = "选用失败：" + str(res.get("error", ""))
		assets_page.notify_candidates_finished(character, variant, expression, message)
		activity.finish(message, false)


func _open_portrait_framing(scope: Dictionary, texture: Texture2D) -> void:
	var pid: String = current_project_id()
	if pid.is_empty() or not is_instance_valid(assets_page.inspector_modal):
		return
	var editor := PortraitFramingModal.new(texture, scope)
	assets_page.inspector_modal.add_child(editor)
	editor.closed.connect(editor.queue_free)
	editor.action_requested.connect(_on_portrait_framing_action.bind(editor, pid, scope))
	editor.open()
	var reference_id: String = str(scope.get("reference", {}).get("id", ""))
	if not reference_id.is_empty():
		var reference: Texture2D = await daemon.request_texture(
			"/api/studio/projects/%s/portraits/framing-ref/%s" % [pid, reference_id.uri_encode()]
		)
		if is_instance_valid(editor) and editor.is_open():
			editor.set_reference_image(reference)


func _on_portrait_framing_action(
	action: String, marks: Dictionary, editor: Control, pid: String, scope: Dictionary
) -> void:
	if pid != current_project_id() or _portrait_apply_pending or _portrait_adoption_pending:
		editor.set_busy(false, "请等待当前素材操作完成。")
		return
	var character: String = str(scope["character"])
	var variant: String = str(scope["variant"])
	var candidate: String = str(scope["candidate_id"])
	var prefix: String = "/api/studio/projects/%s/portraits/%s/" % [pid, character.uri_encode()]
	var calibration: Dictionary = {"marks": marks, "reference_id": scope.get("reference", {}).get("id", "")}
	var body: Dictionary = {"variant": variant, "candidate_id": candidate}
	var endpoint: String
	match action:
		"reference":
			endpoint = "framing-ref"
			body["marks"] = marks
			body["portrait_sha256"] = str(scope.get("portrait_sha256", ""))
		"preview":
			endpoint = "framing-preview"
			body.merge(calibration)
		"adopt":
			endpoint = "adopt"
			body["expression"] = "neutral"
			body["calibration"] = calibration
			body["portrait_sha256"] = str(scope.get("portrait_sha256", ""))
			_portrait_adoption_pending = true
		_:
			return
	var previewing: bool = action == "preview"
	editor.set_busy(true, "正在生成构图预览…" if previewing else "正在保存构图…")
	var result: Dictionary = await daemon.request_json(
		"POST", prefix + endpoint, body, 20.0 if previewing else 0.0
	)
	if action == "adopt":
		_portrait_adoption_pending = false
	if pid != current_project_id():
		return
	if int(result.get("_status", 0)) != 200:
		if is_instance_valid(editor) and editor.is_open():
			editor.set_busy(false, str(result.get("error", "构图处理失败")))
		return
	if previewing:
		if is_instance_valid(editor) and editor.is_open():
			var image := Image.new()
			if image.load_png_from_buffer(Marshalls.base64_to_raw(str(result.get("image", "")))) == OK:
				editor.show_result(ImageTexture.create_from_image(image), result.get("marks", {}))
			else:
				editor.set_busy(false, "无法读取构图预览")
		return
	if is_instance_valid(editor):
		editor.close()
	if action == "adopt":
		await _show_adopted_portrait(pid, character, variant, "neutral")
	else:
		await _refresh_portrait_inventory(pid)
		if assets_page.inspector_matches(character, variant, "neutral"):
			assets_page.set_inspector_busy(false, "已设为项目构图参考")


func _show_adopted_portrait(pid: String, character: String, variant: String, expression: String) -> void:
	_invalidate_character_portraits(character)
	await _refresh_portrait_inventory(pid)
	if pid != current_project_id():
		return
	var serial: int = _portrait_load_serial
	var texture: Texture2D = await daemon.request_texture(
		"/api/studio/projects/%s/portraits/%s/preview?variant=%s&expression=%s&exact=1" %
		[pid, character.uri_encode(), variant.uri_encode(), expression.uri_encode()]
	)
	if pid != current_project_id():
		return
	if serial == _portrait_load_serial and texture != null:
		assets_page.set_preview_image(character, variant, expression, texture)
	assets_page.show_adopted_candidate(character, variant, expression)
	assets_page.set_status("已选用候选 · 可应用到故事包")
	activity.finish("已选用候选")


func _on_delete_candidate(pid: String, character: String, variant: String, expression: String, candidate_id: String) -> void:
	if pid.is_empty() or daemon == null or not daemon.is_ready:
		assets_page.finish_candidate_deletion(pid, character, variant, expression, candidate_id, "删除失败，素材服务未连接")
		return
	var res: Dictionary = await daemon.request_json(
		"DELETE", "/api/studio/projects/%s/portraits/%s/candidates/%s" % [
			pid.uri_encode(), character.uri_encode(), candidate_id.uri_encode()
		]
	)
	var error: String = ""
	if int(res.get("_status", 0)) != 200:
		error = "删除失败，可重试：%s" % str(res.get("error", "素材服务暂时不可用"))
	assets_page.finish_candidate_deletion(pid, character, variant, expression, candidate_id, error)


func _load_portrait_version(character: String, variant: String, expression: String, version: String, preview_key: String) -> void:
	var pid: String = current_project_id()
	var serial: int = _project_selection_serial
	var texture: Texture2D = await daemon.request_texture(
		"/api/studio/projects/%s/portraits/%s/versions/%s?variant=%s&expression=%s" %
		[pid.uri_encode(), character.uri_encode(), version.uri_encode(), variant.uri_encode(), expression.uri_encode()]
	)
	if serial != _project_selection_serial:
		return
	if texture != null:
		assets_page.set_candidate_image(character, preview_key, texture, true)
	elif assets_page.inspector_matches(character, variant, expression):
		assets_page.set_status("历史版本预览读取失败，可重试")


func _load_style_reference_preview(choice: Dictionary, revision: int, picker: Control) -> void:
	var pid: String = current_project_id()
	var kind: String = str(choice.get("kind", ""))
	var subject: String = str(choice.get("id", "")).uri_encode()
	var route: String = "/api/studio/projects/" + pid.uri_encode()
	if kind == "portrait":
		route += "/portraits/%s/preview?exact=1&variant=%s" % [subject, str(choice.get("variant", "default")).uri_encode()]
	else:
		route += "/backgrounds/%s/preview" % subject
	var texture: Texture2D = await daemon.request_texture(route, true)
	if is_instance_valid(picker) and current_project_id() == pid:
		if picker is CheckBox:
			picker.icon = texture
		else:
			picker.set_preview(texture, revision)


func _on_change_portrait_version(character: String, variant: String, expression: String, version: String, image_version: String) -> void:
	var message := "已移入历史版本" if version.is_empty() else "已恢复此版本"
	await _update_portrait(character, "versions", {
		"variant": variant, "expression": expression, "version": version, "image_version": image_version
	}, message)


func _on_change_portrait_facing(character: String, variant: String, facing: String, digest: String) -> void:
	await _update_portrait(character, "facing", {
		"variant": variant, "facing": facing, "portrait_sha256": digest
	}, "已标注原图朝向")


func _update_portrait(character: String, endpoint: String, payload: Dictionary, message: String) -> void:
	var pid: String = current_project_id()
	var variant: String = payload.variant
	var expression: String = payload.get("expression", "neutral")
	if pid.is_empty() or _portrait_apply_pending or _portrait_adoption_pending:
		assets_page.set_inspector_busy(false, "请等待当前素材操作完成")
		return
	_portrait_adoption_pending = true
	var result: Dictionary = await daemon.request_json(
		"POST", "/api/studio/projects/%s/portraits/%s/%s" % [pid.uri_encode(), character.uri_encode(), endpoint], payload
	)
	if pid == current_project_id():
		if int(result.get("_status", 0)) != 200:
			if assets_page.inspector_matches(character, variant, expression):
				assets_page.set_inspector_busy(false, str(result.get("error", "立绘版本更新失败")))
		else:
			assets_page.set_preview_image(character, variant, expression, null)
			_invalidate_character_portraits(character)
			await _refresh_portrait_inventory(pid)
			if pid == current_project_id():
				assets_page.show_adopted_candidate(character, variant, expression)
				assets_page.set_status(message + " · 可应用到故事包")
				if assets_page.inspector_matches(character, variant, expression):
					assets_page.set_inspector_busy(false, message)
	_portrait_adoption_pending = false


func _on_set_importance(character: String, importance: String) -> void:
	var pid: String = current_project_id()
	if pid == "":
		return
	var res: Dictionary = await daemon.request_json(
		"POST", "/api/studio/projects/%s/portraits/%s/importance" % [pid, character], {"importance": importance}
	)
	if pid == current_project_id() and int(res.get("_status", 0)) == 200:
		_invalidate_pages(["chapters", "overview"], false)
		await _refresh_portrait_inventory(pid)


func _on_rebuild_assets() -> void:
	await _apply_assets(current_project_id(), assets_page._subpage)


func _apply_assets(pid: String, scope: String, target: String = "", rematch: bool = false) -> bool:
	if pid == "" or _polling_job_id != "" or _portrait_apply_pending or _background_job_pending:
		return false
	if _portrait_adoption_pending:
		assets_page.set_status("请等待立绘选用完成")
		return false
	_portrait_apply_pending = true
	var action := "匹配素材" if rematch else "应用素材"
	assets_page.set_source_busy(true)
	assets_page.set_status("正在" + action + "…")
	activity.start("正在" + action + "…")
	activity.update_generation({"kind": "rebuild_assets"}, true)
	var res: Dictionary = await daemon.request_json("POST", "/api/studio/projects/" + pid + "/assets/rebuild", {"asset_scope": scope, "asset_target": target, "rematch": rematch})
	if int(res.get("_status", 0)) != 202:
		_portrait_apply_pending = false
		assets_page.set_source_busy(false)
		var message: String = action + "提交失败：" + str(res.get("error", ""))
		if pid == current_project_id():
			assets_page.set_status(message)
		activity.finish(message, false)
		return false
	var job: Dictionary = await _poll_job(str(res.get("job_id", "")), action)
	_portrait_apply_pending = false
	if pid != current_project_id():
		return false
	if str(job.get("status", "")) != "succeeded":
		assets_page.set_status(action + "失败：" + str(job.get("error", "无法确认任务状态")))
		return false
	_invalidate_pages(["overview", "chapters", "stage", "assets"])
	if scope == "portrait":
		_invalidate_character_portraits(target)
	var valid: bool = bool(job.get("summary", {}).get("validation_ok", true))
	var result := "素材已应用到故事包" if valid else "校验失败，已保留原故事包和待应用的更改"
	if valid and rematch:
		var counts: Dictionary = job.get("generation", {})
		result = "没有需要自动匹配的素材"
		if counts.has("matched"):
			result = "库命中 %d 项 · 更新 %d 项 · 占位 %d 项" % [counts.matched, counts.changed, counts.unmatched]
			if scope == "portrait" and int(counts.matched) == 0:
				result += "，请检查作品已启用的立绘库和角色标签"
		activity.finish(result, true)
	assets_page.set_status(result)
	if _current_page == "assets":
		await _load_page_data("assets", null, true)
	else:
		await refresh_current_page()
	return valid


func _sync_inbox_badges_and_panels(ib: Dictionary) -> void:
	_inbox_count = int(ib.get("count", 0))
	var items: Array = ib.get("items", []) if typeof(ib.get("items")) == TYPE_ARRAY else []
	var char_cnt: int = 0
	var stage_cnt: int = 0
	for it in items:
		if typeof(it) == TYPE_DICTIONARY:
			var t: String = str(it.get("type", ""))
			var c: int = int(it.get("count", 1)) if bool(it.get("group", false)) else 1
			if t == "character":
				char_cnt += c
	if char_panel != null and is_instance_valid(char_panel):
		char_panel.review_btn.visible = char_cnt > 0
	if storyboard_panel != null and is_instance_valid(storyboard_panel):
		stage_cnt = storyboard_panel.set_stage_inbox(items)
	pages.set_badge("characters", char_cnt)
	pages.set_badge("stage", stage_cnt)
	pages.set_badge("overview", _inbox_count)
	page_bar.rebuild()
	page_bar.set_current(_current_page)


func _refresh_characters(preview: String = "") -> bool:
	var pid: String = current_project_id()
	if pid == "" or daemon == null or not daemon.is_ready:
		char_panel.set_load_message("请选择作品" if pid == "" else "本地引擎未连接")
		return false
	_character_refresh_serial += 1
	var serial: int = _character_refresh_serial
	var path: String = "/api/studio/projects/%s/entities?view=workshop&preview=%s" % [pid.uri_encode(), preview.uri_encode()]
	var ent_res: Dictionary = await daemon.request_json("GET", path)
	if pid != current_project_id() or serial != _character_refresh_serial:
		return false
	var ready: bool = int(ent_res.get("_status", 0)) == 200
	if ready and is_instance_valid(char_panel):
		char_panel.set_entities_data(ent_res)
	else:
		char_panel.set_load_message("人物与地点加载失败，请重新打开本页。")
	await _ensure_current_inbox(pid)
	return ready and serial == _character_refresh_serial


func _refresh_stage(focus_chapter: Variant = null) -> bool:
	var pid: String = current_project_id()
	if pid == "" or daemon == null or not daemon.is_ready:
		storyboard_panel.set_load_message("请选择作品" if pid == "" else "本地引擎未连接")
		return false
	_stage_refresh_serial += 1
	_scene_request_serial += 1
	_snapshot_request_serial += 1
	var serial: int = _stage_refresh_serial
	var sc_res: Dictionary = await daemon.request_json("GET", "/api/studio/projects/" + pid + "/scenes")
	if pid != current_project_id() or serial != _stage_refresh_serial:
		return false
	var ready: bool = int(sc_res.get("_status", 0)) == 200
	if ready and is_instance_valid(storyboard_panel):
		storyboard_panel.set_characters_catalog(sc_res.get("characters", []))
		storyboard_panel.set_scenes_overview(sc_res, bool(sc_res.get("playable", false)), focus_chapter)
	else:
		storyboard_panel.set_load_message("演出读取失败，请重新打开本页。")
	await _ensure_current_inbox(pid)
	return ready and serial == _stage_refresh_serial


func _refresh_chapters() -> bool:
	var pid: String = current_project_id()
	if pid.is_empty():
		chapters_page.set_load_message("")
		return false
	_chapters_refresh_serial += 1
	var serial: int = _chapters_refresh_serial
	var ch: Dictionary = {}
	if daemon != null and daemon.is_ready:
		ch = await daemon.request_json("GET", "/api/studio/projects/" + pid + "/chapters")
	if serial != _chapters_refresh_serial:
		return false
	if int(ch.get("_status", 0)) != 200:
		if not _loaded_pages.has("chapters"):
			chapters_page.set_load_message("章节读取失败，请重新打开本页。")
		return false
	chapters_page.set_chapters(ch)
	chapters_page.set_load_message("")
	await _ensure_current_inbox(pid)
	return serial == _chapters_refresh_serial


func _ensure_current_inbox(pid: String) -> void:
	if _inbox_current or pid != current_project_id():
		return
	var serial: int = _inbox_request_serial
	var ib: Dictionary = await daemon.request_json("GET", "/api/studio/projects/" + pid + "/inbox")
	if serial == _inbox_request_serial and pid == current_project_id() and int(ib.get("_status", 0)) == 200:
		_inbox_current = true
		_sync_inbox_badges_and_panels(ib)


func _on_estimate_chapters(indices: Array) -> void:
	var pid: String = current_project_id()
	if _offline_text or pid == "" or indices.is_empty():
		return
	var res: Dictionary = await daemon.request_json(
		"POST", "/api/studio/projects/" + pid + "/chapters", {"chapter_indices": indices, "estimate_only": true, "cumulative": true, "force": true}
	)
	if pid == current_project_id() and int(res.get("_status", 0)) == 200 and indices == chapters_page._picked_indices():
		chapters_page.set_estimate(res)


func _on_select_story_chapters(offline: Variant = null) -> void:
	_story_chapter_selection = {"project_id": current_project_id(), "offline": offline}
	await open_page("chapters")


func _start_quick_trial(indices: Array) -> void:
	if indices.is_empty() or _job_busy or current_project_id().is_empty():
		return
	var first := [indices.min()]
	if _chapters_offline():
		_on_generate_chapters(first, false, false, "trial")
		return
	var serial := _project_selection_serial
	var dialog := UIModal.new("快速试玩", "从所选第 %d 章开篇开始" % (first[0] + 1), "zap", Vector2(480, 296))
	var detail := UITheme.label("只向已配置的文本模型发送开篇约 3000 字及片段内的标注，短章取全章。服务可能收费。临时试玩不写入作品，完整生成会重新制作。", "text_primary")
	detail.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	dialog.body.add_child(detail)
	var cancel := dialog.add_footer_button("取消")
	cancel.pressed.connect(dialog.close)
	var proceed := dialog.add_footer_button("生成并试玩", "primary", "zap")
	proceed.pressed.connect(func() -> void:
		dialog.close()
		if serial == _project_selection_serial:
			_on_generate_chapters(first, false, false, "trial")
	)
	import_dialog.get_parent().add_child(dialog)
	dialog.closed.connect(dialog.queue_free)
	dialog.open()
	cancel.grab_focus()


func _chapters_offline() -> bool:
	if _current_page == "chapters" and _story_chapter_selection.get("project_id") == current_project_id() and _story_chapter_selection.get("offline") is bool:
		return _story_chapter_selection["offline"]
	return _offline_text


func _on_generate_chapters(indices: Array, direct_stage: bool = false, force: bool = false, mode: String = "full") -> bool:
	var pid: String = current_project_id()
	if pid == "" or indices.is_empty() or _polling_job_id != "" or _job_busy:
		return false
	var selection_serial: int = _project_selection_serial
	var origin_page: String = _current_page
	var story_selection: bool = origin_page == "chapters" and _story_chapter_selection.get("project_id") == pid
	var trial := mode == "trial"
	var request: Dictionary = {"chapter_indices": indices, "cumulative": not trial, "force": force, "offline": _chapters_offline()}
	if mode == "reuse":
		request["reuse_preview_only"] = true
	elif trial:
		request["quick_trial"] = true
	_set_job_busy(true)
	activity.start("正在截取开篇…" if trial else ("正在沿用已有试玩…" if mode == "reuse" else "正在提交所选章节…"))
	var res: Dictionary = await daemon.request_json(
		"POST", "/api/studio/projects/" + pid + "/chapters", request
	)
	var status: int = int(res.get("_status", 0))
	if status != 202:
		_set_job_busy(false)
		activity.finish(_friendly_submit_error(status, res), false)
		return false
	var job: Dictionary = await _poll_job(str(res.get("job_id", "")), "快速试玩" if trial else "章节生成")
	if pid != current_project_id():
		return false
	if trial:
		var result: Dictionary = job.get("summary", {})
		if selection_serial != _project_selection_serial or origin_page != _current_page or not is_visible_in_tree():
			return false
		if job.get("status") != "succeeded" or not result.get("validation_ok", false) or not result.get("quick_trial", false):
			return false
		activity.finish("快速试玩完成 · %d 字 · 可继续完整生成" % result.char_count, true)
		play_package_requested.emit(str(result.pack_dir), str(result.entry_scene))
		return true
	_invalidate_pages()
	if selection_serial != _project_selection_serial:
		await refresh_projects()
		return false
	var succeeded: bool = str(job.get("status", "")) == "succeeded" and bool(job.get("summary", {}).get("validation_ok", true))
	if succeeded:
		chapters_page.clear_selection()
		var summary: Dictionary = job.get("summary", {})
		var added: String = ChaptersPageScript.describe_visual_gaps(summary.get("new_visual_gaps", {}))
		activity.finish("章节已纳入作品" if added == "" else "章节已纳入作品 · 新增待补 %s" % added, true)
	await refresh_projects(false)
	if selection_serial != _project_selection_serial:
		return false
	if succeeded:
		_generation_summary(job, pid)
	if succeeded and (direct_stage or story_selection) and origin_page == _current_page:
		await open_page("stage", int(indices[0]) if indices.size() == 1 else -1)
	else:
		await refresh_current_page()
	return succeeded


func _set_job_busy(busy: bool) -> void:
	_job_busy = busy
	overview_page.set_busy(busy)
	if assets_page != null and is_instance_valid(assets_page):
		assets_page.set_source_busy(busy)
	if chapters_page != null and is_instance_valid(chapters_page):
		chapters_page.set_busy(busy)
	if char_panel != null and is_instance_valid(char_panel):
		char_panel.set_busy(busy)
	if storyboard_panel != null and is_instance_valid(storyboard_panel):
		storyboard_panel.set_busy(busy)


func _open_generation_review() -> void:
	var pid: String = current_project_id()
	await open_page("overview")
	if pid == current_project_id() and _current_page == "overview":
		overview_page.focus_section("inbox")


func _control_generation(action: String) -> void:
	var job_id: String = _polling_job_id
	if job_id.is_empty() or not _control_pending.is_empty():
		return
	_control_pending = job_id
	_control_epoch += 1
	var response: Dictionary = await daemon.request_json(
		"POST", "/api/studio/jobs/%s/%s" % [job_id.uri_encode(), action], {}, 8.0
	)
	if _control_pending != job_id:
		return
	_control_pending = ""
	_control_epoch += 1
	if _polling_job_id != job_id:
		return
	if int(response.get("_status", 0)) != 200:
		activity.log_line("操作未生效，正在刷新任务状态。%s" % str(response.get("error", "")))
	elif str(response.get("project_id", "")) == current_project_id():
		activity.update_generation(response)


func _generation_summary(job: Dictionary, pid: String) -> void:
	if pid != current_project_id() or _polling_job_id != "" or activity.state != "success":
		return
	var summary: Dictionary = job.get("summary", {})
	if not bool(summary.get("validation_ok", false)):
		return
	var g: Dictionary = job.get("generation", {})
	if not g.is_empty():
		activity.show_summary(g, not str(_current_project.get("pack_dir", "")).is_empty())


func _poll_job(job_id: String, kind_cn: String) -> Dictionary:
	_polling_job_id = job_id
	_control_pending = ""
	_set_job_busy(true)
	var last_stage: String = ""
	var status_failures: int = 0
	var started: int = Time.get_ticks_msec()
	while _polling_job_id != "":
		await get_tree().create_timer(0.25).timeout
		var epoch: int = _control_epoch
		var j: Dictionary = await daemon.request_json("GET", "/api/studio/jobs/" + job_id, null, 8.0)
		if _polling_job_id != job_id or epoch != _control_epoch:
			continue
		if int(j.get("_status", 0)) != 200:
			status_failures += 1
			if status_failures >= 5:
				_polling_job_id = ""
				_set_job_busy(false)
				var message: String = "连续无法读取任务状态，后台任务可能仍在运行"
				activity.finish(message, false)
				return {"status": "failed", "error": message}
			activity.set_progress(kind_cn, "正在重连任务状态", 0.0)
			continue
		status_failures = 0
		var st: String = str(j.get("status", ""))
		var frac: float = float(j.get("progress", 0.0))
		var stg_raw: String = str(j.get("current_stage")) if j.get("current_stage") != null else ""
		var stg_cn: String = str(STAGE_LABELS.get(stg_raw, stg_raw if stg_raw != "" else "排队准备中"))
		var elapsed: float = maxf(float(j.get("elapsed_s", 0.0)), (Time.get_ticks_msec() - started) / 1000.0)
		var indeterminate: bool = st == "queued" or bool(j.get("progress_indeterminate", false))
		var show_fraction: bool = not indeterminate and not stg_cn.begins_with("已处理 ")
		var detail: String = "%s · %.0f%%" % [stg_cn, frac * 100.0] if show_fraction else stg_cn
		activity.set_progress(kind_cn, detail, 0.0 if indeterminate else frac, float(j.get("cost_cny", 0.0)), elapsed)
		var logs_raw: Variant = j.get("logs", [])
		if typeof(logs_raw) == TYPE_ARRAY and not (logs_raw as Array).is_empty():
			activity.sync_logs(logs_raw as Array)
		elif stg_cn != last_stage:
			last_stage = stg_cn
			activity.log_line(stg_cn)
		if j.get("kind") in ["full_build", "extract_characters", "build_story", "rebuild_assets", "apply_exploration"] and j.get("project_id") == current_project_id():
			activity.update_generation(j, not _control_pending.is_empty())
		if st in ["cancelled", "succeeded", "failed"]:
			var receipt := UIActivityBar.text_receipt(j.get("generation", {}))
			if not receipt.is_empty():
				activity.log_line(receipt)
			_polling_job_id = ""
			_set_job_busy(false)
		if st == "cancelled":
			activity.set_idle("已取消快速试玩" if kind_cn == "快速试玩" else "生成已取消 · 已保存的结果可在下次生成时复用")
			return j
		if st == "succeeded":
			var valid: bool = bool(j.get("summary", {}).get("validation_ok", true))
			activity.finish(kind_cn + ("完成" if valid else "未通过故事包校验") + _image_receipt(j), valid)
			return j
		elif st == "failed":
			activity.finish("%s失败：%s" % [kind_cn, str(j.get("error", ""))] + _image_receipt(j), false)
			return j
	return {}


static func _image_receipt(job: Dictionary) -> String:
	return ArtPlan.receipt_text([job.get("summary", {}).get("receipt", {})])


static func _friendly_submit_error(status: int, res: Dictionary) -> String:
	match status:
		402:
			return "已超过预算上限，任务未提交（%s）" % str(res.get("error", ""))
		403:
			return "本作品已锁定仅本地，不能使用远程服务"
		409:
			return "需要先在连接中心确认发送到远程服务"
	return "任务提交失败：" + str(res.get("error", res))


func _on_inbox_action(item_id: String, action: String, item: Dictionary) -> void:
	var pid: String = current_project_id()
	if pid == "":
		return
	if action == "open":
		var target: String = str(item.get("page", "stage"))
		await open_page(target)
		if pid == current_project_id() and target == "stage" and _current_page == target:
			var ref: Dictionary = item.get("ref", {})
			if ref.has("scene_id") or ref.has("segment_id"):
				storyboard_panel.jump_to_ref(str(ref.get("scene_id", "")), str(ref.get("segment_id", "")))
		return
	var merging: bool = action == "merge"
	if merging:
		if _character_merge_pending or _polling_job_id != "":
			return
		_begin_character_merge()
	var res: Dictionary = await daemon.request_json(
		"POST", "/api/studio/projects/%s/inbox/%s/resolve" % [pid, item_id.uri_encode()], {"action": action}
	)
	if int(res.get("_status", 0)) == 200 and pid == current_project_id():
		if merging and bool(res.get("applied", false)):
			_invalidate_pages()
			await refresh_projects()
			_report_character_merge(bool(res.get("result", {}).get("rebuild", {}).get("ok", true)))
		else:
			_invalidate_pages(["overview"])
			if _current_page == "overview":
				await _load_page_data("overview", null, true)
			else:
				await _ensure_current_inbox(pid)
		if merging and not bool(res.get("applied", false)):
			_finish_character_merge("未找到可合并的角色", false)
	elif merging:
		_finish_character_merge("角色合并请求失败：" + str(res.get("error", res)), false)
	else:
		activity.finish("处理失败：" + str(res.get("error", res)), false)


## 大厅调用的公开入口（设计文档 6.16.2）：大厅不直接操作内部控件，只走这些方法。
func open_import_dialog() -> void:
	import_dialog.open_modal()


func open_settings_dialog(section: String = "") -> void:
	await _open_settings(section)


func open_pack_file_dialog() -> void:
	open_pack_dialog.popup_centered_ratio(0.65)


func open_project_by_id(project_id: String, resume_page: String = "", wait_for_page: bool = true) -> bool:
	for idx in range(_projects.size()):
		if str(_projects[idx].get("project_id", "")) == project_id:
			var same_project: bool = project_id == current_project_id()
			_select_shelf(idx)
			await _load_project_at(idx, false)
			var target_page: String = _current_page if same_project else "overview"
			if not resume_page.is_empty():
				target_page = resume_page
			if wait_for_page:
				await open_page(target_page)
			else:
				open_page(target_page)
			return true
	return false


func projects_snapshot() -> Array:
	return _projects.duplicate(true)


func current_project_id() -> String:
	return str(_current_project.get("project_id", ""))





func refresh_theme() -> void:
	if _bg == null:
		return
	_bg.color = UITheme.col("bg_primary")
	step_tabs.custom_minimum_size.y = UITheme.px(180)
	if theme_selector != null:
		UIInputStyle.apply(theme_selector)


## 兼容旧 ItemList 接口：`project_list.select(i)` / `.item_count` 供冒烟测试与截图脚本使用。
class _ShelfFacade extends RefCounted:
	var _owner: Object
	var item_count: int:
		get:
			return (_owner as Object).get("_shelf_cards").size()

	func _init(owner: Object) -> void:
		_owner = owner

	func select(index: int) -> void:
		_owner.call("_select_shelf", index)

	func clear() -> void:
		_owner.call("_clear_shelf")


func boot_studio(p_host: Node, ext_url: String = "", ext_token: String = "") -> bool:
	plugin_host = p_host
	apply_theme_by_id(UITheme.theme_id if UITheme.theme_id != "" else "default_ink_dark")

	daemon = DaemonClientScript.new()
	add_child(daemon)
	_engine_connecting = true
	var ok: bool = await daemon.connect_or_spawn(ext_url, ext_token)
	_engine_connecting = false
	if library_view != null and library_view.visible:
		refresh_libraries()
	if not ok:
		status_chip.text = "本地引擎未就绪"
		status_chip.tone = "danger"
		status_chip.set_icon("alert-triangle")
		activity.finish("本地引擎未就绪，请检查 Python 环境", false)
		return false

	status_chip.text = "引擎已连接"
	status_chip.tone = "success"
	status_chip.set_icon("check-circle")
	status_chip.tooltip_text = daemon.base_url
	activity.set_idle("空闲就绪 · 引擎 " + daemon.base_url)
	await _sync_plugins_and_settings(not ext_url.is_empty())
	await refresh_projects(false)
	return true


func apply_theme_by_id(tid: String) -> void:
	var spec: Dictionary = ThemeRegistryScript.default_theme_spec()
	if plugin_host != null and plugin_host.themes_by_id.has(tid):
		spec = plugin_host.themes_by_id[tid]
	else:
		for t in _themes:
			if typeof(t) == TYPE_DICTIONARY and str(t.get("id", "")) == tid:
				spec = t
				break
	UITheme.apply(spec)


func _sync_plugins_and_settings(external_startup := false) -> void:
	var plug_res: Dictionary = await daemon.request_json("GET", "/api/studio/plugins")
	extensions_panel.set_plugins_data(plug_res)
	_themes = plug_res.get("themes", []) if typeof(plug_res.get("themes")) == TYPE_ARRAY else []
	if plan_page != null:
		var packs_res: Dictionary = await daemon.request_json("GET", "/api/studio/packs")
		var preset_list: Variant = packs_res.get("preset", [])
		if int(packs_res.get("_status", 0)) == 200 and typeof(preset_list) == TYPE_ARRAY:
			import_dialog.set_available_presets(preset_list)
			_preset_names.clear()
			for preset in preset_list:
				_preset_names[preset.id] = preset.name
	theme_selector.clear()
	_theme_ids.clear()
	for t in _themes:
		if typeof(t) == TYPE_DICTIONARY and bool(t.get("valid", true)):
			var tid: String = str(t.get("id", ""))
			theme_selector.add_item(str(t.get("name", tid)))
			_theme_ids.append(tid)

	var st_res: Dictionary = await daemon.request_json("GET", "/api/studio/settings")
	_set_text_model_state(st_res)
	_apply_ui_scale(st_res)
	if external_startup:
		apply_window_resolution(str(st_res.get("window_resolution", "")))
	var active_tid: String = str(st_res.get("active_theme", "default_ink_dark"))
	var idx: int = _theme_ids.find(active_tid)
	if idx >= 0:
		theme_selector.select(idx)
	apply_theme_by_id(active_tid)


func _set_text_model_state(settings: Dictionary) -> void:
	var demo := bool(settings.get("demo_mode", false))
	var endpoint := not str(settings.get("base_url", "")).is_empty()
	var allowed: bool = settings.get("locality") == "local" or bool(settings.get("allow_remote", false))
	model_configured = demo or (endpoint and allowed)
	model_detail = "演示模式" if demo else ""
	_text_setup.visible = endpoint and not allowed and not demo
	if _text_setup.visible:
		model_detail = "远程分析未授权" if settings.get("api_key_configured", false) else "离线模式"
		_text_setup.text = model_detail + " · 设置文本模型"
		_text_setup.tooltip_text = "可直接离线生成。使用远程模型时，请先开启「允许远程文本分析」并保存。"
	_offline_text = demo or not model_configured
	chapters_page.offline_text = _offline_text


func _refresh_model_state() -> void:
	var st: Dictionary = await daemon.request_json("GET", "/api/studio/settings")
	_set_text_model_state(st)
	model_state_changed.emit(model_configured, model_detail)
	_invalidate_pages(["overview", "chapters", "assets"], false)
	await refresh_current_page()


func _on_theme_selected(index: int) -> void:
	if index < 0 or index >= _theme_ids.size():
		return
	var tid: String = _theme_ids[index]
	apply_theme_by_id(tid)
	if daemon != null and daemon.is_ready:
		await daemon.request_json("PUT", "/api/studio/settings", {"active_theme": tid})


func _phase_info(ph: String) -> Dictionary:
	match ph:
		"characters_ready":
			return {"text": "选角就绪", "tone": "info", "progress": 0.5, "step": 1}
		"story_ready":
			return {"text": "可试玩", "tone": "success", "progress": 1.0, "step": 2}
	return {"text": "已切分", "tone": "neutral", "progress": 0.2, "step": 0}


func _clear_shelf() -> void:
	for card in _shelf_cards:
		if is_instance_valid(card):
			card.queue_free()
	_shelf_cards.clear()
	if _empty_state != null and is_instance_valid(_empty_state):
		_empty_state.queue_free()
		_empty_state = null


func _select_shelf(index: int) -> void:
	_selected_project_index = index
	for i in range(_shelf_cards.size()):
		_shelf_cards[i].selected = (i == index)


func refresh_projects(refresh_page: bool = true) -> void:
	if daemon == null or not daemon.is_ready or _refresh_projects_busy:
		return
	_refresh_projects_busy = true
	var res: Dictionary = await daemon.request_json("GET", "/api/studio/projects")
	if int(res.get("_status", 0)) != 200 or not res.get("projects") is Array:
		_refresh_projects_busy = false
		return
	_projects = res["projects"]
	project_catalog_loaded = true
	_clear_shelf()
	var keep_idx: int = -1
	var cur_id: String = str(_current_project.get("project_id", ""))
	if _projects.is_empty():
		_empty_state = UIEmptyState.new("library", "书架还是空的", "导入一部小说，几分钟内即可得到可玩的视觉小说原型。", "导入新小说")
		_empty_state.action_pressed.connect(func() -> void: import_dialog.open_modal())
		shelf_box.add_child(_empty_state)
	for i in range(_projects.size()):
		var p: Dictionary = _projects[i]
		var info: Dictionary = _phase_info(str(p.get("phase", "")))
		var card: UIBookCard = UIBookCard.new(str(p.get("title", "")), str(info["text"]), str(info["tone"]), float(info["progress"]))
		var idx: int = i
		card.pressed.connect(func() -> void:
			_select_shelf(idx)
			await _load_project_at(idx)
		)
		shelf_box.add_child(card)
		_shelf_cards.append(card)
		if str(p.get("project_id", "")) == cur_id:
			keep_idx = i
	if keep_idx >= 0:
		_select_shelf(keep_idx)
		await _load_project_at(keep_idx, refresh_page)
	elif not _projects.is_empty():
		_select_shelf(0)
		await _load_project_at(0, refresh_page)
	else:
		_set_current_project({})
	_refresh_projects_busy = false



func _on_project_selected(index: int) -> void:
	await _load_project_at(index)


func _load_project_at(index: int, refresh_page: bool = true) -> void:
	if index < 0 or index >= _projects.size():
		return
	_set_current_project(_projects[index])
	var pid: String = str(_current_project.get("project_id", ""))
	project_header_lbl.text = "《%s》" % str(_current_project.get("title", pid))
	if refresh_page:
		await refresh_current_page()


func _set_current_project(project: Dictionary) -> void:
	var previous_id: String = current_project_id()
	_current_project = project
	if previous_id == current_project_id():
		return
	_project_selection_serial += 1
	if activity != null:
		activity.clear_generation()
	_invalidate_pages()
	_character_portrait_revisions.clear()
	_story_chapter_selection.clear()
	char_panel.set_project(current_project_id())
	storyboard_panel.reset_project()
	if _current_page == "stage" and current_project_id() != "":
		storyboard_panel.begin_loading()
	chapters_page.set_chapters({})
	_sync_inbox_badges_and_panels({})
	_portrait_load_serial += 1
	_portrait_selection_serial += 1
	_portrait_versions.clear()
	if is_instance_valid(_asset_picker_layer):
		_asset_picker_layer.hide()
		_asset_picker_layer.queue_free()
	_asset_picker_layer = null
	assets_page.set_project(current_project_id())


func _on_storyboard_scene_selected(sc_id: String) -> void:
	var pid: String = str(_current_project.get("project_id", ""))
	if pid == "" or sc_id == "":
		return
	_scene_request_serial += 1
	_snapshot_request_serial += 1
	var serial: int = _scene_request_serial
	var det: Dictionary = await daemon.request_json("GET", "/api/studio/projects/" + pid + "/scenes/" + sc_id.uri_encode())
	if serial != _scene_request_serial or storyboard_panel._cur_scene_id != sc_id:
		return
	if int(det.get("_status", 0)) == 200:
		storyboard_panel.set_scene_detail(det)
	else:
		storyboard_panel.set_load_message("")
		storyboard_panel.seg_preview_lbl.text = "本幕台本读取失败，可重新选择场次。"


func _on_storyboard_segment_selected(sc_id: String, seg_id: String) -> void:
	var pid: String = str(_current_project.get("project_id", ""))
	if pid == "" or sc_id == "" or seg_id == "":
		return
	_snapshot_request_serial += 1
	var serial: int = _snapshot_request_serial
	var snap: Dictionary = await daemon.request_json(
		"GET", "/api/studio/projects/%s/scenes/%s/snapshot?segment_id=%s" % [
			pid, sc_id.uri_encode(), seg_id.uri_encode()
		]
	)
	if serial == _snapshot_request_serial and storyboard_panel._cur_seg_id == seg_id and int(snap.get("_status", 0)) == 200:
		storyboard_panel.set_stage_snapshot(snap)


func _on_import_preview(payload: Dictionary, revision: int) -> void:
	if daemon == null or not daemon.is_ready:
		import_dialog.show_preview({"error": "本地引擎未连接"}, revision)
		return
	# 粘贴时会自动触发预览，不能把未提交的正文发往外部 Studio。
	if not str(daemon.base_url).trim_prefix("http://127.0.0.1:").is_valid_int():
		import_dialog.show_preview({"error": "仅连接本机引擎时可预览分章"}, revision)
		return
	var result: Dictionary = await daemon.request_json("POST", "/api/studio/projects/import-preview", payload)
	import_dialog.show_preview(result, revision)


func _on_import_submitted(payload: Dictionary) -> void:
	if import_dialog.importing:
		return
	if _polling_job_id != "":
		import_dialog.set_error("当前有后台生成任务正在进行，请等待完成后再导入")
		return
	if daemon == null or not daemon.is_ready:
		import_dialog.set_error("本地引擎未连接，无法导入")
		return
	import_dialog.set_importing(true)
	activity.start("导入小说")
	var started: int = Time.get_ticks_msec()
	var request: Dictionary = payload.duplicate()
	request["async"] = true
	var res: Dictionary = await daemon.request_json("POST", "/api/studio/projects/import", request)
	var status: int = int(res.get("_status", 0))
	var project: Dictionary = {}
	var error: String = ""
	if status == 202:
		var job: Dictionary = await _wait_background_job(str(res["job_id"]), func(stage: String, progress: float, indeterminate: bool, _elapsed: float) -> void:
			var elapsed: float = (Time.get_ticks_msec() - started) / 1000.0
			import_dialog.update_import_progress(stage, progress, indeterminate, elapsed)
			activity.set_progress("导入小说", stage, 0.0 if indeterminate else progress, 0.0, elapsed)
		)
		if str(job.get("status", "")) == "succeeded":
			project = job.get("summary", {})
		else:
			error = str(job.get("error", "无法确认导入结果"))
	elif status == 201:
		project = res
	else:
		error = str(res.get("error", "无法提交导入任务"))
	if str(project.get("project_id", "")).is_empty():
		var message: String = "导入失败：" + (error if not error.is_empty() else "未收到作品信息")
		import_dialog.set_importing(false)
		import_dialog.set_error(message)
		activity.finish(message, false)
		return
	_set_current_project(project)
	var elapsed: float = (Time.get_ticks_msec() - started) / 1000.0
	import_dialog.update_import_progress("正在打开作品概览", 0.0, true, elapsed)
	activity.set_progress("导入小说", "正在打开作品概览", 0.0, 0.0, elapsed)
	await refresh_projects(false)
	open_page("overview")
	activity.finish("导入完成：《%s》" % str(project.get("title", "")))
	import_dialog.set_importing(false)
	import_dialog.close()
	project_imported.emit(str(project["project_id"]))


func _start_job(kind: String, offline: bool, force: bool, target_scenes: Variant = null) -> void:
	var pid: String = str(_current_project.get("project_id", ""))
	if pid == "" or _polling_job_id != "" or _job_busy:
		return
	var kind_cn: String = {
		"extract_characters": "识别人物与地点",
		"draft_story_brief": "生成作品简介",
		"build_story": "舞台剧本生成",
	}.get(kind, "扩展工具")
	_set_job_busy(true)
	activity.start("正在启动：%s%s" % [kind_cn, "（离线规则）" if offline else ""])
	var req_body: Dictionary = {"kind": kind, "offline": offline, "force": force}
	if target_scenes != null:
		req_body["scenes"] = target_scenes
	var res: Dictionary = await daemon.request_json("POST", "/api/studio/projects/" + pid + "/jobs", req_body)
	if int(res.get("_status", 0)) != 202:
		_set_job_busy(false)
		activity.finish(_friendly_submit_error(int(res.get("_status", 0)), res), false)
		return
	var job: Dictionary = await _poll_job(str(res.get("job_id", "")), kind_cn)
	if pid != current_project_id():
		await refresh_projects(false)
		return
	if kind == "draft_story_brief":
		if job.get("status") == "succeeded":
			overview_page.show_story_brief_draft(str(job.get("summary", {}).get("story_brief", "")))
		return
	_invalidate_pages()
	if job.get("status") != "succeeded" or not bool(job.get("summary", {}).get("validation_ok", true)):
		return
	await refresh_projects(false)
	if pid != current_project_id():
		return
	if kind == "run_tool":
		var tres: Variant = job.get("summary", {}).get("tool_result", {})
		if typeof(tres) == TYPE_DICTIONARY:
			extensions_panel.show_tool_result(tres)
		await open_page("tools")
	else:
		_generation_summary(job, pid)
		await open_page("characters" if kind == "extract_characters" else "stage")


func _on_single_override(ovr: Dictionary) -> void:
	await _on_batch_overrides([ovr])


func apply_playback_fix(change: Dictionary, pid: String) -> String:
	if pid.is_empty() or pid != current_project_id():
		return "当前工坊作品已切换"
	var res: Dictionary = await daemon.request_json("POST", "/api/studio/projects/" + pid + "/overrides", change)
	if int(res.get("_status", 0)) != 200:
		return str(res.get("error", "保存失败"))
	_invalidate_pages()
	return "" if res.get("rebuild", {}).get("ok", false) else "修改已保存，重新组包未通过校验"


func _on_batch_overrides(batch: Array) -> void:
	var pid: String = str(_current_project.get("project_id", ""))
	if pid == "" or batch.is_empty() or _polling_job_id != "" or _character_merge_pending:
		if _polling_job_id != "":
			activity.log_line("⚠ 正在后台生成中，请等待任务完成后再提交修改")
		return
	var merging: bool = batch.any(func(ovr: Dictionary) -> bool: return ovr.get("op") == "merge_characters")
	if merging:
		_begin_character_merge()
	var validation_ok: bool = true
	for ovr in batch:
		var res: Dictionary = await daemon.request_json("POST", "/api/studio/projects/" + pid + "/overrides", ovr)
		if int(res.get("_status", 0)) != 200:
			if merging:
				_finish_character_merge("角色合并请求失败：" + str(res.get("error", res)), false)
			else:
				activity.finish("修正未生效：" + str(res.get("error", res)), false)
			return
		if pid == current_project_id():
			_invalidate_pages()
		if merging:
			validation_ok = validation_ok and bool(res.get("rebuild", {}).get("ok", true))
	if merging:
		await refresh_projects()
		_report_character_merge(validation_ok)
	else:
		activity.finish("人工修正已叠加并增量刷新")
		await refresh_projects()


func _begin_character_merge() -> void:
	_character_merge_pending = true
	char_panel.set_merge_pending(true)
	activity.start("正在合并角色")
	activity.set_progress("正在合并角色", "正在保存合并并刷新作品", 0.0)


func _report_character_merge(validation_ok: bool) -> void:
	var message: String = "角色已合并" if validation_ok else "角色已合并，故事包校验未通过"
	_finish_character_merge(message, validation_ok)


func _finish_character_merge(message: String, ok: bool) -> void:
	_character_merge_pending = false
	char_panel.set_merge_pending(false)
	activity.finish(message, ok)


func _on_delete_override(ovr_id: String) -> void:
	var pid: String = str(_current_project.get("project_id", ""))
	if pid == "" or ovr_id == "" or _polling_job_id != "":
		return
	var res: Dictionary = await daemon.request_json("DELETE", "/api/studio/projects/%s/overrides/%s" % [pid, ovr_id.uri_encode()])
	if int(res.get("_status", 0)) == 200:
		activity.finish("已撤销修正（%s）" % ovr_id)
		if pid == current_project_id():
			_invalidate_pages()
		await refresh_projects()


func _open_settings(section: String = "") -> void:
	if _opening_settings or settings_dialog.is_open() or not is_instance_valid(daemon):
		return
	_opening_settings = true
	settings_dialog.restore_focus_on_close(get_viewport().gui_get_focus_owner())
	var cat: Dictionary = await daemon.request_json("GET", "/api/studio/backends")
	if int(cat.get("_status", 0)) == 200:
		settings_dialog.set_catalog(cat)
	var st: Dictionary = await daemon.request_json("GET", "/api/studio/settings")
	settings_dialog.load_from_dict(st)
	if section != "":
		settings_dialog.select_section(section)
	settings_dialog.open()
	_opening_settings = false
	var bud: Dictionary = await daemon.request_json("GET", "/api/studio/budget")
	if int(bud.get("_status", 0)) == 200:
		settings_dialog.show_budget_status(bud)


func _on_fetch_models_requested(override: Dictionary) -> void:
	var request_id: int = settings_dialog.text_request_id
	var res: Dictionary = await daemon.request_json("POST", "/api/studio/settings/list-models", override)
	if request_id == settings_dialog.text_request_id:
		settings_dialog.set_available_models(res)


func _on_sync_image_from_text(override: Dictionary) -> void:
	var res: Dictionary = await daemon.request_json("POST", "/api/studio/settings/sync-image-from-text", override)
	if int(res.get("_status", 0)) == 200:
		var cat: Dictionary = await daemon.request_json("GET", "/api/studio/backends")
		if int(cat.get("_status", 0)) == 200:
			settings_dialog.set_catalog(cat)
		settings_dialog.load_from_dict(res)
		settings_dialog.set_status("已复用文本网关和密钥。请选择生图模型，并核对服务授权。", "success")
		await _refresh_model_state()
	else:
		settings_dialog.set_status("同步失败：" + str(res.get("error", res)), "danger")


func _on_fetch_image_models(override: Dictionary) -> void:
	var request_id: int = settings_dialog.image_request_id
	var res: Dictionary = await daemon.request_json("POST", "/api/studio/settings/list-image-models", override)
	if request_id == settings_dialog.image_request_id:
		settings_dialog.set_available_image_models(res)


func _on_run_image_sandbox(payload: Dictionary) -> void:
	if _image_sandbox_pending:
		return
	_image_sandbox_pending = true
	var request: Dictionary = payload.duplicate()
	request["async"] = true
	var res: Dictionary = await daemon.request_json("POST", "/api/studio/settings/test-image-render", request, 15.0)
	if int(res.get("_status", 0)) == 202:
		var job: Dictionary = await _wait_background_job(str(res["job_id"]), func(stage: String, progress: float, indeterminate: bool, elapsed: float) -> void:
			settings_dialog.update_sandbox_progress("%s · 已用时 %.0f 秒" % [stage, elapsed], progress, indeterminate)
		)
		res = job.get("summary", {})
		if str(job.get("status", "")) != "succeeded":
			res["error"] = job.get("error", "试生失败")
	elif int(res.get("_status", 0)) != 200:
		res["error"] = _friendly_submit_error(int(res.get("_status", 0)), res)
	var tex: Texture2D = null
	if bool(res.get("ok", false)):
		var case_id: String = str(res.get("case_id", ""))
		if case_id.is_empty():
			tex = await daemon.request_texture("/api/studio/settings/image-sandbox-preview")
			_transient_portrait = {"id": "current", "title": "本次试生", "model": res.get("model", ""), "height_cm": res.get("height_cm")}
			_transient_portrait_tex = tex
			res["case_id"] = "current"
		else:
			_transient_portrait.clear()
			_transient_portrait_tex = null
			tex = await daemon.request_texture("/api/studio/settings/portrait-cases/" + case_id.uri_encode())
		if tex == null:
			var saved: String = "成图已存入定妆照案例，可重新打开查看" if not case_id.is_empty() else "成图已返回，但预览读取失败"
			res["ok"] = false
			res["error"] = saved
	_image_sandbox_pending = false
	settings_dialog.show_sandbox_result(res, tex)
	if res.has("receipt"):
		var budget: Dictionary = await daemon.request_json("GET", "/api/studio/budget")
		if int(budget.get("_status", 0)) == 200:
			settings_dialog.show_budget_status(budget)


func _open_inspector_portrait_image(title: String, texture: Texture2D, background: String) -> void:
	if portrait_case_viewer.is_open():
		return
	portrait_case_viewer.restore_focus_on_close(get_viewport().gui_get_focus_owner())
	portrait_case_viewer.open_image(title, texture, background)


func _open_portrait_cases(initial_case: String) -> void:
	if portrait_case_viewer.is_open() or not is_instance_valid(daemon):
		return
	_portrait_case_open_serial += 1
	var serial: int = _portrait_case_open_serial
	settings_dialog.set_process_unhandled_key_input(false)
	portrait_case_viewer.closed.connect(settings_dialog.set_process_unhandled_key_input.bind(true), CONNECT_ONE_SHOT)
	portrait_case_viewer.restore_focus_on_close(get_viewport().gui_get_focus_owner())
	portrait_case_viewer.begin_loading()
	var response: Dictionary = await daemon.request_json("GET", "/api/studio/settings/portrait-cases")
	if not portrait_case_viewer.is_open() or serial != _portrait_case_open_serial:
		return
	if int(response.get("_status", 0)) != 200 and _transient_portrait.is_empty():
		portrait_case_viewer.show_error("案例读取失败。关闭窗口后可重试。")
		return
	var cases: Array = response.get("cases", [])
	if not _transient_portrait.is_empty():
		cases.push_front(_transient_portrait)
	portrait_case_viewer.set_cases(cases, initial_case)


func _load_portrait_case(case_id: String) -> void:
	if case_id == "current":
		portrait_case_viewer.set_case_image(case_id, _transient_portrait_tex)
		return
	if _portrait_case_requests.has(case_id):
		return
	_portrait_case_requests[case_id] = true
	var texture: Texture2D = await daemon.request_texture("/api/studio/settings/portrait-cases/" + case_id.uri_encode())
	_portrait_case_requests.erase(case_id)
	portrait_case_viewer.set_case_image(case_id, texture)



func _on_backend_test(capability: String, override: Dictionary) -> void:
	var request_id: int = settings_dialog.image_request_id
	var res: Dictionary = await daemon.request_json("POST", "/api/studio/settings/test/" + capability, override)
	if capability == "image" and request_id != settings_dialog.image_request_id:
		return
	settings_dialog.show_backend_test_result(capability, res)


func _on_confirm_remote(capability: String, backend_id: String, confirmed: bool, values: Dictionary) -> void:
	var res: Dictionary = await daemon.request_json(
		"POST", "/api/studio/settings/confirm-remote",
		{"capability": capability, "backend": backend_id, "confirmed": confirmed, "values": values}
	)
	settings_dialog.remote_result(capability, backend_id, res)


func _on_save_settings(patch: Dictionary) -> void:
	var res: Dictionary = await daemon.request_json("PUT", "/api/studio/settings", patch)
	if int(res.get("_status", 0)) == 200:
		settings_dialog.set_status("配置已保存", "success")
		settings_dialog.close()
		if patch.has("window_resolution"):
			apply_window_resolution(str(res.window_resolution))
		if patch.has("ui_scale"):
			_apply_ui_scale(res)
		await _refresh_model_state()
	else:
		settings_dialog.set_status("保存失败：" + str(res.get("error", res)), "danger")


func _on_probe_settings(patch: Dictionary) -> void:
	var request_id: int = settings_dialog.text_request_id
	var res: Dictionary = await daemon.request_json("POST", "/api/studio/settings/test-llm", patch)
	if request_id != settings_dialog.text_request_id:
		return
	if bool(res.get("ok", false)):
		settings_dialog.set_status("连通成功：模型 %s，耗时 %d ms" % [str(res.get("model", "")), int(res.get("latency_ms", 0))], "success")
	else:
		settings_dialog.set_status("连通失败 [%s]：%s" % [str(res.get("error_type", "Error")), str(res.get("error", ""))], "danger")


func _on_play_pressed() -> void:
	_on_play_scene_pressed("")


func _on_play_chapter_pressed(pack_dir: String, sc_id: String) -> void:
	if pack_dir == "":
		_on_play_scene_pressed(sc_id)
	elif not _portrait_apply_pending:
		play_package_requested.emit(pack_dir, sc_id)
	else:
		assets_page.set_status("素材正在应用，请完成后再开始游玩")


func _on_play_scene_pressed(sc_id: String) -> void:
	if _portrait_apply_pending:
		assets_page.set_status("素材正在应用，请完成后再开始游玩")
		return
	var pack_dir: String = str(_current_project.get("pack_dir", ""))
	if pack_dir != "":
		play_package_requested.emit(pack_dir, sc_id)


func _on_external_pack_picked(p: String) -> void:
	var target: String = p.get_base_dir() if p.get_file() == "manifest.json" else p
	play_package_requested.emit(target, "")


func preview_web(pid: String = "") -> void:
	if pid == "":
		pid = str(_current_project.get("project_id", ""))
	if pid == "" or _opening_web:
		return
	var host := get_tree().root
	if _portrait_apply_pending or daemon == null:
		UIToast.show_on(host, "请等待工坊就绪后再试玩", "warning")
		return
	_opening_web = true
	var res: Dictionary = await daemon.request_json("POST", "/api/studio/projects/" + pid.uri_encode() + "/web-preview", {}, 30.0)
	_opening_web = false
	var url := str(res.get("url", ""))
	if int(res.get("_status", 0)) != 200 or not url.begins_with("http://127.0.0.1:"):
		UIToast.show_on(host, "无法打开网页试玩 · " + str(res.get("error", "请检查本地引擎")).left(42), "danger")
	elif OS.shell_open(url) != OK:
		DisplayServer.clipboard_set(url)
		UIToast.show_on(host, "无法启动浏览器，试玩地址已复制", "warning")


func _show_export_dialog() -> void:
	var pid := str(_current_project.get("project_id", ""))
	if pid == "" or _opening_export or daemon == null:
		return
	if _portrait_apply_pending or _polling_job_id != "":
		activity.finish("请等待当前任务完成后再导出", false)
		return
	_opening_export = true
	var options: Dictionary = await daemon.request_json("GET", "/api/studio/export-options", null, 6.0)
	_opening_export = false
	if pid != str(_current_project.get("project_id", "")):
		return
	if int(options.get("_status", 0)) != 200:
		activity.finish("无法读取发布选项，请检查本地引擎", false)
		return
	var active_tid: String = _theme_ids[theme_selector.selected] if theme_selector.selected >= 0 and theme_selector.selected < _theme_ids.size() else "default_ink_dark"
	if _export_parent == "":
		_export_parent = OS.get_system_dir(OS.SYSTEM_DIR_DOCUMENTS).path_join("Novel2Stage")
	var dialog := preload("res://scripts/workshop/export_dialog.gd").new(
		str(_current_project.get("title", pid)), bool(options.get("windows", false)), _export_parent
	)
	import_dialog.get_parent().add_child(dialog)
	dialog.closed.connect(dialog.queue_free)
	dialog.submitted.connect(func(targets: Array[String], directory: String, rights: String) -> void:
		var result: Dictionary = await daemon.request_json(
			"POST", "/api/studio/projects/" + pid.uri_encode() + "/export",
			{"out_dir": directory, "theme_id": active_tid, "targets": targets,
			 "public": not rights.is_empty(), "source_rights": rights if not rights.is_empty() else null}
		)
		if int(result.get("_status", 0)) == 200:
			_export_parent = directory
			activity.finish("游戏已导出 · " + str(result.export_dir))
		dialog.finish(result)
	)
	dialog.open()


func _on_run_studio_tool(tool_id: String, tool_params: Dictionary) -> void:
	var pid: String = str(_current_project.get("project_id", ""))
	if pid == "" or _polling_job_id != "":
		return
	activity.start("正在运行扩展工具：" + tool_id)
	var res: Dictionary = await daemon.request_json(
		"POST", "/api/studio/projects/" + pid + "/jobs",
		{"kind": "run_tool", "tool_id": tool_id, "tool_params": tool_params}
	)
	if int(res.get("_status", 0)) != 202:
		activity.finish("扩展工具提交失败：" + str(res.get("error", res)), false)
		return
	_polling_job_id = str(res.get("job_id", ""))
	while _polling_job_id != "":
		await get_tree().create_timer(0.20).timeout
		var j: Dictionary = await daemon.request_json("GET", "/api/studio/jobs/" + _polling_job_id)
		var st: String = str(j.get("status", ""))
		var frac: float = float(j.get("progress", 0.0))
		activity.set_progress("扩展工具", "%s · %.0f%%" % [str(j.get("current_stage", tool_id)), frac * 100.0], frac)
		if st == "succeeded":
			_polling_job_id = ""
			activity.finish("扩展工具执行完成（%s）" % tool_id)
			if pid == current_project_id():
				_invalidate_pages()
			var tres: Variant = j.get("summary", {}).get("tool_result", {})
			if typeof(tres) == TYPE_DICTIONARY:
				extensions_panel.show_tool_result(tres)
			await _sync_plugins_and_settings()
			await refresh_projects(false)
			break
		elif st == "failed":
			_polling_job_id = ""
			activity.finish("扩展工具失败：" + str(j.get("error", "")), false)
			break


func delete_project_by_id(project_id: String) -> bool:
	if project_id == "" or daemon == null or not daemon.is_ready:
		return false
	var res: Dictionary = await daemon.request_json("DELETE", "/api/studio/projects/" + project_id.uri_encode())
	if int(res.get("_status", 0)) == 200:
		_library_cache.erase(project_id)
		_clear_library_items()
		if str(_current_project.get("project_id", "")) == project_id:
			_set_current_project({})
		await refresh_projects()
		return true
	activity.finish("删除失败：" + str(res.get("error", res)), false)
	return false


func update_project_meta_by_id(project_id: String, patch: Dictionary) -> bool:
	if project_id == "" or daemon == null or not daemon.is_ready:
		return false
	var res: Dictionary = await daemon.request_json("PUT", "/api/studio/projects/" + project_id.uri_encode(), patch)
	if int(res.get("_status", 0)) == 200:
		await refresh_projects()
		return true
	return false


func set_project_cover_by_id(project_id: String, source_path: String) -> Texture2D:
	if project_id == "" or source_path == "" or daemon == null or not daemon.is_ready:
		return null
	var res: Dictionary = await daemon.request_json(
		"POST", "/api/studio/projects/%s/cover" % project_id.uri_encode(), {"source_path": source_path}
	)
	if int(res.get("_status", 0)) == 200:
		await refresh_projects()
		return await load_project_cover(project_id)
	return null


func load_project_cover(project_id: String) -> Texture2D:
	if project_id == "" or daemon == null or not daemon.is_ready:
		return null
	var img: Image = Image.new()
	for p in _projects:
		if typeof(p) == TYPE_DICTIONARY and str(p.get("project_id", "")) == project_id:
			var wdir: String = str(p.get("workspace_dir", ""))
			var cov_path: String = wdir.path_join("cover.png")
			if FileAccess.file_exists(cov_path) and img.load(cov_path) == OK:
				return ImageTexture.create_from_image(img)
	return await daemon.request_texture("/api/studio/projects/%s/cover" % project_id.uri_encode())

func _apply_ui_scale(st: Dictionary) -> void:
	var sc: float = float(st.get("ui_scale", UITheme.user_scale))
	if sc >= 0.7 and sc <= 2.2 and absf(UITheme.user_scale - sc) > 0.01:
		UITheme.user_scale = sc
		var cur_tid: String = _theme_ids[theme_selector.selected] if theme_selector != null and theme_selector.selected >= 0 and theme_selector.selected < _theme_ids.size() else "default_ink_dark"
		apply_theme_by_id(cur_tid)


static func apply_window_resolution(res_str: String) -> void:
	if DisplayServer.get_name() == "headless":
		return
	if res_str == "fullscreen":
		DisplayServer.window_set_mode(DisplayServer.WINDOW_MODE_FULLSCREEN)
	elif res_str == "maximized":
		DisplayServer.window_set_mode(DisplayServer.WINDOW_MODE_MAXIMIZED)
	elif "x" in res_str:
		var parts: PackedStringArray = res_str.split("x")
		if parts.size() == 2 and parts[0].is_valid_int() and parts[1].is_valid_int():
			var target_sz: Vector2i = Vector2i(parts[0].to_int(), parts[1].to_int())
			if DisplayServer.window_get_mode() != DisplayServer.WINDOW_MODE_WINDOWED:
				DisplayServer.window_set_mode(DisplayServer.WINDOW_MODE_WINDOWED)
			if DisplayServer.window_get_size() != target_sz:
				DisplayServer.window_set_size(target_sz)
