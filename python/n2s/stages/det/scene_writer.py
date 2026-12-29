"""Emit stage, sound, effect and branching blocks into a single scene."""

from typing import Any

from n2s.core.ids import block_id
from n2s.core.models import (
    AssetRequest,
    ChoiceBlock,
    ChoiceOption,
    CommandBlock,
    DialogueBlock,
    EffectBlock,
    InlineBlock,
    NarrationBlock,
    SceneBlock,
    SourceRef,
    ThoughtBlock,
    TransitionSpec,
)
from n2s.core.models_internal import (
    DirectedChoiceIntent,
    DirectedMusicCue,
    Issue,
    SceneDirection,
    ScenePlan,
    Segment,
    SegmentAnnotation,
    StagedScenePlan,
)
from n2s.core.performance import EFFECT_SOUNDS
from n2s.stages.det.assembly_assets import AssemblyAssets
from n2s.stages.det.assembly_source import (
    AssemblySource,
    SceneOptions,
    _remap_char,
    _unique_block_id,
)
from n2s.stages.det.s5_staging import TURN_ORIGIN, scene_cast
from n2s.stages.det.scene_cues import SceneCues


class SceneWriter:
    def __init__(
        self,
        story: AssemblySource,
        assets: AssemblyAssets,
        options: SceneOptions,
        used_block_ids: set[str],
        plan: ScenePlan,
        sc_dir: SceneDirection,
        sc_staged: StagedScenePlan,
        scene_segments: list[Segment],
    ) -> None:
        self.story = story
        self.assets = assets
        self.options = options
        self.used_block_ids = used_block_ids
        self.plan = plan
        self.sc_dir = sc_dir
        self.sc_staged = sc_staged
        self.scene_segments = scene_segments
        self.cues = SceneCues(story, options, plan, sc_dir, scene_segments)
        self.blocks: list[SceneBlock] = []
        self.before_commands: dict[str, list[CommandBlock]] = {}
        self.on_stage: set[str] = set()
        self.new_shows: set[str] = set()
        self.turned_placements: dict[tuple[str, str], list[CommandBlock]] = {}
        self.opening_portraits: dict[str, CommandBlock] = {}
        self.suppressed_commands: set[str] = set()
        self.acted: set[str] = set()
        self.timed_faces: set[str] = set()
        self.waits = 0
        self.emitted_text = False
        self.loc_id = self.plan.location_id or (
            self.story.entities.locations[0].id if self.story.entities.locations else "loc_default"
        )
        self.bg_id = self.assets.background(
            self.loc_id, plan.time_of_day, plan.weather, sc_dir.background_asset
        )
        self.cg_remaining = 0
        self.cg_groups = 0
        self.effective_present = (
            scene_cast(plan, scene_segments, story.ann_by_seg, story.redirects)
            if plan.characters_present
            else set()
        )

        self.pending_verbatim_lead: dict[str, Any] | None = None
        self.last_spoken_block: tuple[DialogueBlock | ThoughtBlock, str] | None = None

    def stage_command(self, raw_cmd: CommandBlock, at_seg_id: str) -> CommandBlock:
        cmd = raw_cmd.model_copy(deep=True)
        cmd.id = _unique_block_id(cmd.id, self.used_block_ids)
        cmd.character = _remap_char(cmd.character, self.story.redirects)
        entry_line = cmd.extensions.pop("n2s.entrance_sentence", None)
        motion = cmd.extensions.get("n2s.entrance")
        if motion and cmd.command == "show":
            entry = self.cues.entry_timings.get((at_seg_id, entry_line, cmd.character))
            steps = []
            if entry:
                try:
                    sentence = self.cues.entry_sources[at_seg_id].sentences[entry_line].text
                    steps = entry.timed_steps(sentence, motion["origin"])
                except (ValueError, IndexError) as error:
                    if self.options.issues is not None:
                        self.options.issues.append(
                            Issue(
                                level="warning",
                                code="S8_ENTRANCE",
                                location=at_seg_id,
                                message=str(error),
                            )
                        )
            if steps:
                motion["steps"] = [step.model_dump(exclude_none=True) for step in steps]
                if cmd.transition:
                    cmd.transition.duration = sum(step.duration_ms for step in steps) / 1000
            cmd.facing = next(
                (step["facing"] for step in reversed(motion["steps"]) if step.get("facing")),
                cmd.facing,
            )
        if cmd.character and cmd.command == "show":
            if cmd.character not in self.on_stage:
                self.new_shows.add(cmd.id)
            self.on_stage.add(cmd.character)
        elif cmd.character and cmd.command == "hide":
            self.on_stage.discard(cmd.character)
        turn_source = cmd.extensions.pop(TURN_ORIGIN, None)
        if turn_source and cmd.character:
            self.turned_placements.setdefault((turn_source, cmd.character), []).append(cmd)
        if cmd.command in ("show", "expression"):
            self._prepare_portrait(cmd, at_seg_id)
        self.blocks.append(cmd)
        return cmd

    def _prepare_portrait(self, cmd: CommandBlock, at_seg_id: str) -> None:
        if not cmd.character or cmd.character not in self.story.char_by_id:
            return
        character = self.story.char_by_id[cmd.character]
        anonymous = cmd.extensions.get("n2s.anonymous") or self.story.before_reveal(
            character, at_seg_id
        )
        if cmd.command == "show" and (cmd.backstage or anonymous):
            if cmd.backstage:
                cmd.extensions.pop("n2s.entrance", None)
            cmd.extensions["n2s.anonymous"] = True
            cmd.variant = None
        if (
            cmd.backstage
            or not cmd.expression
            or cmd.character in ("char_unknown", "char_crowd", "char_narrator")
        ):
            return
        variant = (
            None if anonymous else cmd.variant or self.plan.character_variants.get(cmd.character)
        )
        self.assets.portrait(character, variant, cmd.expression, action=cmd.action)

    def music_cue(self, cue: DirectedMusicCue | None) -> bool:
        if cue is None:
            return False
        asset = None
        if cue.action == "play" and cue.tag and cue.tag != "silence":
            asset = self.assets.music(cue.tag, self.plan.chapter_id)
        pause_ext: dict[str, float] = {}
        if asset is None and self.emitted_text and self.waits < 2:
            pause_ext = {"n2s.stage_pause": 0.55}
            self.waits += 1
        self.blocks.append(
            CommandBlock(
                id=_unique_block_id(
                    block_id(cue.at_segment, "music_cue", cue.at_sentence), self.used_block_ids
                ),
                command="music",
                action="play" if asset else "stop",
                asset=asset,
                fade=1.5,
                condition=self.story.ann_by_seg[cue.at_segment].condition
                if cue.at_segment in self.story.ann_by_seg
                else None,
                extensions=pause_ext,
            )
        )
        return bool(pause_ext)

    def pause(self, seg_id: str, at_sentence: int = 0, *, already_paused: bool = False) -> None:
        if already_paused or not self.emitted_text or self.waits >= 2:
            return
        dur = self.cues.pause_beats.get((seg_id, at_sentence))
        if dur is None or dur <= 0:
            return
        self.waits += 1
        self.blocks.append(
            CommandBlock(
                id=_unique_block_id(block_id(seg_id, "wait", at_sentence), self.used_block_ids),
                command="wait",
                duration=dur,
                condition=self.story.ann_by_seg[seg_id].condition
                if seg_id in self.story.ann_by_seg
                else None,
            )
        )

    def can_merge_narration(self, s: Segment, a: SegmentAnnotation) -> bool:
        return (
            a.block_type not in ("dialogue", "thought")
            and a.edited_text is None
            and a.presentation != "condensed"
            and not a.condition
            and s.id not in self.cues.choices_by_seg
        )

    def line_effects(self, target_seg_id: str, at_sentence: int = 0) -> None:
        annotation = self.story.ann_by_seg.get(target_seg_id)
        condition = annotation.condition if annotation else None
        sounds = self.cues.sfx_by_seg.get(target_seg_id, [])
        effects: dict[int | None, list[EffectBlock]] = {}
        for eff_idx, item in enumerate(self.cues.effects_by_seg.get(target_seg_id, [])):
            if item.evidence_text and annotation and annotation.edited_text is not None:
                continue
            if any(
                item.params.get(k) and item.params[k] not in self.on_stage
                for k in ("target", "source")
            ):
                continue
            tags = EFFECT_SOUNDS.get(item.effect, (item.effect,))
            sync = next(
                (
                    i
                    for i, sound in enumerate(sounds)
                    if sound.tag in tags and item.at_sentence in (None, sound.at_sentence)
                ),
                None,
            )
            line = (
                item.at_sentence
                if item.at_sentence is not None
                else (sounds[sync].at_sentence if sync is not None else 0)
            )
            if line != at_sentence:
                continue
            effects.setdefault(sync, []).append(
                EffectBlock(
                    id=_unique_block_id(
                        block_id(target_seg_id, "eff", eff_idx), self.used_block_ids
                    ),
                    effect=item.effect,
                    action=item.action,
                    params=dict(item.params),
                    condition=condition,
                )
            )
        previous = ""
        for sfx_idx, intent in enumerate(sounds):
            if intent.at_sentence != at_sentence:
                continue
            if previous:
                # Pause after the paired visual so it starts on the same frame as its sound.
                gap = 0.15 if previous in ("whoosh", "sword_swing") else 0.24
                self.blocks[-1].extensions["n2s.stage_pause"] = gap
            self.blocks.append(
                CommandBlock(
                    id=_unique_block_id(
                        block_id(target_seg_id, "sfx", sfx_idx), self.used_block_ids
                    ),
                    command="sfx",
                    asset=self.assets.sfx(intent.tag),
                    condition=condition,
                )
            )
            self.blocks.extend(effects.get(sfx_idx, []))
            previous = intent.tag

        if at_sentence != 0:
            self.blocks.extend(effects.get(None, []))
            return
        for cg_idx, cg_item in enumerate(self.cues.cgs_by_seg.get(target_seg_id, [])):
            raw_cg_id = cg_item.cg_id if cg_item.cg_id.startswith("cg.") else f"cg.{cg_item.cg_id}"
            cg_asset_id = self.assets.overrides.get(raw_cg_id, raw_cg_id)
            self.assets.requests[cg_asset_id] = (
                AssetRequest(
                    kind="cg",
                    location=self.loc_id,
                    time_of_day=self.plan.time_of_day,
                    weather=self.plan.weather,
                    tag=cg_item.cg_id,
                    tags=cg_item.characters,
                    prompt_hint=cg_item.prompt_hint or cg_item.title,
                ),
                "#C8964A",
            )
            self.blocks.append(
                CommandBlock(
                    id=_unique_block_id(
                        block_id(target_seg_id, "event_cg", cg_idx), self.used_block_ids
                    ),
                    command="background",
                    asset=cg_asset_id,
                    transition=TransitionSpec(type="dissolve", duration=0.65),
                    condition=condition,
                    extensions={
                        "n2s.event_cg": True,
                        "n2s.cg_id": cg_item.cg_id,
                        "n2s.cg_title": cg_item.title,
                        "n2s.cg_turns": cg_item.turns,
                        "n2s.cg_characters": cg_item.characters,
                    },
                )
            )
            self.cg_remaining = cg_item.turns
            self.cg_groups = 2 * cg_item.turns + 1
        for ip_idx, ip_item in enumerate(self.cues.items_by_seg.get(target_seg_id, [])):
            raw_ip_id = (
                ip_item.item_id
                if ip_item.item_id.startswith("item.")
                else f"item.{ip_item.item_id}"
            )
            ip_asset_id = self.assets.overrides.get(raw_ip_id, raw_ip_id)
            self.assets.requests.setdefault(
                ip_asset_id,
                (
                    AssetRequest(
                        kind="item",
                        tag=ip_item.item_id,
                        prompt_hint=ip_item.prompt_hint or ip_item.label,
                    ),
                    "#D4A356",
                ),
            )
            self.blocks.append(
                CommandBlock(
                    id=_unique_block_id(
                        block_id(target_seg_id, "item_popup", ip_idx), self.used_block_ids
                    ),
                    command="item_popup",
                    asset=ip_asset_id,
                    condition=condition,
                    extensions={
                        "n2s.item_id": ip_item.item_id,
                        "n2s.item_label": ip_item.label,
                        "n2s.item_description": ip_item.description,
                    },
                )
            )
        self.blocks.extend(effects.get(None, []))

    def inline_block(
        self, ib: InlineBlock, ref_seg: Segment, is_canon_opt: bool, opt_idx: int, ib_idx: int
    ) -> InlineBlock:
        ib_copy = ib.model_copy(deep=True)
        base_bid = ib_copy.id or block_id(ref_seg.id, f"opt{opt_idx}_{ib_copy.type}", ib_idx)
        ib_copy.id = _unique_block_id(base_bid, self.used_block_ids)

        if isinstance(ib_copy, (DialogueBlock, ThoughtBlock, NarrationBlock)):
            if isinstance(ib_copy, (DialogueBlock, ThoughtBlock)):
                spk = _remap_char(ib_copy.speaker, self.story.redirects) or "char_unknown"
                if spk not in self.story.char_by_id:
                    spk = "char_unknown"
                ib_copy.speaker = spk
                c_obj = self.story.char_by_id.get(spk)
                expr = ib_copy.expression or (c_obj.default_expression if c_obj else "neutral")
                ib_copy.expression = expr
                if c_obj is not None and self.story.before_reveal(c_obj, ref_seg.id):
                    ib_copy.extensions["n2s.anonymous"] = True
                    ib_copy.display_name_override = self.story.anonymous_name(
                        c_obj, ref_seg, ib_copy.display_name_override
                    )
                elif c_obj and spk not in ("char_unknown", "char_crowd", "char_narrator"):
                    var = self.plan.character_variants.get(spk)
                    self.assets.portrait(c_obj, var, expr, action=ib_copy.action)
            elif isinstance(ib_copy, NarrationBlock) and ib_copy.actor:
                act_id = _remap_char(ib_copy.actor, self.story.redirects)
                ib_copy.actor = act_id if act_id in self.story.char_by_id else None
                if (
                    ib_copy.actor
                    and ib_copy.expression
                    and ib_copy.actor not in ("char_unknown", "char_crowd", "char_narrator")
                ):
                    ac_obj = self.story.char_by_id[ib_copy.actor]
                    ac_var = self.plan.character_variants.get(ib_copy.actor)
                    self.assets.portrait(ac_obj, ac_var, ib_copy.expression, action=ib_copy.action)

            if ib_copy.target:
                tgt_id = _remap_char(ib_copy.target, self.story.redirects)
                ib_copy.target = tgt_id if tgt_id in self.story.char_by_id else None

            if not ib_copy.source_refs:
                match_kind = (
                    "exact" if (is_canon_opt and ib_copy.text == ref_seg.text) else "derived"
                )
                ib_copy.source_refs = [
                    SourceRef(
                        segment=ref_seg.id,
                        char_start=ref_seg.char_start,
                        char_end=ref_seg.char_end,
                        match=match_kind,
                    )
                ]
                if match_kind == "derived":
                    ib_copy.presentation = "condensed"
            elif any(r.match != "exact" for r in ib_copy.source_refs):
                ib_copy.presentation = "condensed"

        elif isinstance(ib_copy, CommandBlock):
            if ib_copy.character:
                remapped_c = _remap_char(ib_copy.character, self.story.redirects)
                if remapped_c and remapped_c in self.story.char_by_id:
                    ib_copy.character = remapped_c
                    self._prepare_portrait(ib_copy, ref_seg.id)
        return ib_copy

    def choice_block(
        self,
        c_intent: DirectedChoiceIntent,
        ref_seg: Segment,
        captured_seg_blocks: list[SceneBlock],
    ) -> ChoiceBlock:
        cid = _unique_block_id(
            c_intent.id or block_id(ref_seg.id, "choice", 0),
            self.used_block_ids,
        )
        final_options: list[ChoiceOption] = []

        if c_intent.replace_segment and captured_seg_blocks:
            inline_captured: list[InlineBlock] = [
                b for b in captured_seg_blocks if not isinstance(b, ChoiceBlock)
            ]
            first_text = next(
                (
                    b.text
                    for b in inline_captured
                    if isinstance(b, (DialogueBlock, ThoughtBlock, NarrationBlock))
                ),
                ref_seg.text,
            )
            canon_label = c_intent.canon_option_text or first_text
            final_options.append(
                ChoiceOption(
                    id="opt_canon",
                    text=canon_label,
                    lineage="canon",
                    blocks=inline_captured,
                )
            )

        for o_idx, opt in enumerate(c_intent.options):
            is_canon = opt.lineage == "canon"
            prepared_blocks = [
                self.inline_block(ib, ref_seg, is_canon, o_idx + 1, ib_idx)
                for ib_idx, ib in enumerate(opt.blocks)
            ]
            opt_id = (
                opt.id
                if opt.id != "opt_01" or len(final_options) == 0
                else f"opt_{len(final_options) + 1:02d}"
            )
            final_options.append(
                opt.model_copy(
                    update={
                        "id": opt_id,
                        "blocks": prepared_blocks,
                    }
                )
            )

        return ChoiceBlock(
            id=cid,
            prompt=c_intent.prompt,
            source_refs=[
                SourceRef(
                    segment=ref_seg.id,
                    char_start=ref_seg.char_start,
                    char_end=ref_seg.char_end,
                    match="exact",
                )
            ],
            options=final_options,
            extensions=c_intent.extensions,
        )
