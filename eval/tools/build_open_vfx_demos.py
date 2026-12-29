"""Build offline Godot previews using the built-in stage effects."""

from pathlib import Path

from build_lantern_stage_demo import _apply_art

from n2s.core.io import atomic_write_json
from n2s.core.models import AssetsFile, CommandBlock, EffectBlock, Scene, SceneBlock, TransitionSpec
from n2s.core.models_internal import (
    DirectedEffectIntent,
    DirectedSfxIntent,
    EntityCharacter,
    EntityLocation,
    EntityTable,
    SceneAnnotationsDocument,
    SceneDirection,
    SceneDirectionDocument,
    ScenePlan,
    ScenePlanDocument,
    SegmentAnnotation,
    StagedScenePlan,
    StagedScenesDocument,
)
from n2s.core.vocab import load_vocab
from n2s.ingest import ingest_text
from n2s.player.runner import pack_storypack
from n2s.stages.det.s8_assemble import assemble_package

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "build" / "open-vfx"
LEFT = "char_ji_yan"
RIGHT = "char_meng_zhou"
WUXIA_PORTRAIT_POINTS = {LEFT: {"weapon": [0.40, 0.36]}, RIGHT: {"guard": [0.49, 0.24]}}
SHOWCASES = {
    "common": (
        "通用特效 · 灰尘与火星",
        [
            ("纪砚脚边扬起一团浅灰。", "dust_puff", LEFT, "footsteps"),
            ("孟舟碰响了铜扣，几点火星闪过衣襟。", "character_hit", RIGHT, "impact"),
            ("孟舟靴边也腾起一小团灰。", "dust_puff", RIGHT, None),
        ],
    ),
    "wuxia": (
        "武侠特效 · 试剑",
        [
            ("纪砚往前踏了半步，石缝里的细尘散开。", "dust_puff", LEFT, "footsteps"),
            ("纪砚横挥木剑，刃光擦着孟舟的木鞘飞过。", "impact_slash", RIGHT, "whoosh"),
            ("木鞘一颤，孟舟握紧了手。", "character_hit", RIGHT, "impact"),
        ],
    ),
    "xianxia": (
        "仙侠特效 · 借月试阵",
        [
            ("纪砚脚下的阵纹沿石面亮起。", "magic_circle", LEFT, None),
            ("纪砚一振剑，冷色剑气掠过孟舟身前。", "impact_slash", RIGHT, "whoosh"),
            ("一点灵光撞在护符上，转瞬散去。", "character_hit", RIGHT, "impact"),
        ],
    ),
}


def _time_wuxia_cues(scene: Scene, slash_duration: float) -> None:
    impact_sound = next(
        block
        for block in scene.blocks
        if isinstance(block, CommandBlock) and block.asset == "sfx.impact"
    )
    hit = next(
        block
        for block in scene.blocks
        if isinstance(block, EffectBlock) and block.effect == "character_hit"
    )
    hit.params["target_point"] = "guard"
    timed: list[SceneBlock] = []
    for block in scene.blocks:
        if block is impact_sound or block is hit:
            continue
        if isinstance(block, CommandBlock) and block.asset == "sfx.footsteps":
            timed.append(
                CommandBlock(
                    id="b_wuxia_step",
                    command="act",
                    character=LEFT,
                    action="step_forward",
                    extensions={"n2s.stage_pause": 0.22},
                )
            )
        elif isinstance(block, CommandBlock) and block.asset == "sfx.whoosh":
            timed.extend(
                (
                    CommandBlock(
                        id="b_wuxia_close_distance",
                        command="move",
                        character=LEFT,
                        to_position="M",
                        transition=TransitionSpec(type="slide", duration=0.16),
                        extensions={"n2s.stage_pause": 0.16},
                    ),
                    CommandBlock(
                        id="b_wuxia_raise_sword",
                        command="act",
                        character=LEFT,
                        action="rush_in",
                        extensions={"n2s.stage_pause": 0.10},
                    ),
                )
            )
        timed.append(block)
        if isinstance(block, EffectBlock) and block.effect == "impact_slash":
            block.params["target_point"] = "guard"
            block.extensions["n2s.stage_pause"] = round(slash_duration * 0.58, 3)
            timed.extend((impact_sound, hit))
            timed.append(
                CommandBlock(
                    id="b_wuxia_recoil",
                    command="act",
                    character=RIGHT,
                    action="tremble",
                    extensions={"n2s.stage_pause": 0.12},
                )
            )
    scene.blocks = timed


def build_demo(fx_id: str, *, timed: bool = False) -> Path:
    title, beats = SHOWCASES[fx_id]
    if timed:
        title = "武侠特效 · 接招"
        beats = [
            beats[0],
            ("纪砚提剑一扫，孟舟用木鞘接住，腕上一震。", "impact_slash", RIGHT, "whoosh"),
            ("孟舟放下木鞘，掸了掸袖口。", "character_hit", RIGHT, "impact"),
        ]
    location = EntityLocation(id="loc_fx_courtyard", display_name="练习小院")
    cast = [
        EntityCharacter(id=LEFT, display_name="纪砚", name_color="#78A4CC"),
        EntityCharacter(id=RIGHT, display_name="孟舟", name_color="#8BAE9B"),
    ]
    script = "\n".join([f"{title}，按空格逐个查看。", *(beat[0] for beat in beats)])
    doc = ingest_text(script, source_name=f"{title}.txt")
    scene = ScenePlan(
        scene_key=doc.paragraphs[0].id,
        chapter_id=doc.chapters[0].id,
        start_paragraph=doc.paragraphs[0].id,
        end_paragraph=doc.paragraphs[-1].id,
        title=title,
        location_id=location.id,
        time_of_day="dusk",
        characters_present=[c.id for c in cast],
    )
    annotations = {seg.id: SegmentAnnotation(segment_id=seg.id) for seg in doc.segments}
    portrait_dir = OUTPUT / "portraits"
    use_full_body = all(
        (portrait_dir / f"{actor.removeprefix('char_')}_neutral.png").is_file()
        for actor in (LEFT, RIGHT)
    )
    staging = StagedScenePlan(
        scene_key=scene.scene_key,
        initial_commands=[
            CommandBlock(
                id=f"b_open_fx_cast_{position}",
                command="show",
                character=who,
                expression="neutral",
                position=position,
                facing=facing,
                transition=TransitionSpec(type="instant", duration=0),
            )
            for who, position, facing in (
                (LEFT, "L1", "right"),
                (RIGHT, "R1", "right" if use_full_body else "left"),
            )
        ],
    )
    direction = SceneDirection(scene_key=scene.scene_key)
    segments_by_paragraph = {seg.paragraph_id: seg.id for seg in doc.segments}
    audio_library = ROOT / "plugins" / "libraries" / "cc0_fx_foley"
    for para, (_, effect, actor, sfx) in zip(doc.paragraphs[1:], beats, strict=True):
        at = segments_by_paragraph[para.id]
        params = {"target": actor}
        if effect in ("dust_puff", "impact_slash", "magic_circle"):
            params["intensity"] = 1.0
        if effect == "impact_slash":
            params["source"] = LEFT
            annotations[at].actor = RIGHT if timed else LEFT
            annotations[at].action = "none" if timed else "look"
        elif effect == "character_hit":
            annotations[at].actor = actor
            annotations[at].action = "tremble" if fx_id == "wuxia" and not timed else "none"
        else:
            annotations[at].actor = actor
            if fx_id == "wuxia" and effect == "dust_puff" and not timed:
                annotations[at].action = "step_forward"
        direction.effects.append(DirectedEffectIntent(effect=effect, at_segment=at, params=params))
        if sfx and (audio_library / "library.json").is_file():
            direction.sfx.append(DirectedSfxIntent(tag=sfx, at_segment=at))

    output_id = f"{fx_id}_timed" if timed else fx_id
    pack_dir = OUTPUT / output_id
    pkg = assemble_package(
        doc,
        EntityTable(characters=cast, locations=[location]),
        ScenePlanDocument(scenes=[scene]),
        SceneAnnotationsDocument(annotations=list(annotations.values())),
        pack_dir,
        staged_doc=StagedScenesDocument(scenes=[staging]),
        direction_doc=SceneDirectionDocument(scenes=[direction]),
        title=title,
        license_spdx="CC0-1.0",
        library_dirs=[audio_library],
    )
    _apply_art(
        pack_dir,
        ROOT / "build" / "lantern-stage-art",
        portrait_dir=portrait_dir if use_full_body else None,
    )
    if timed and use_full_body:
        assets_path = pack_dir / pkg.manifest.files.assets
        assets = AssetsFile.model_validate_json(assets_path.read_bytes())
        for asset in assets.assets:
            points = WUXIA_PORTRAIT_POINTS.get(asset.request.character or "")
            if asset.kind == "portrait" and points is not None:
                asset.extensions["stage_anchors"] = points
        atomic_write_json(assets_path, assets)
    for scene_id, result in pkg.scenes.items():
        if use_full_body:
            result.extensions["n2s.stage_framing"] = "wide"
        if timed:
            _time_wuxia_cues(
                result, load_vocab().effects["impact_slash"].params["duration"].default
            )
        atomic_write_json(pack_dir / pkg.manifest.files.scenes / f"{scene_id}.json", result)
    return pack_storypack(pack_dir, OUTPUT / f"{output_id}.storypack")


if __name__ == "__main__":
    for selected in SHOWCASES:
        print(build_demo(selected))
    print(build_demo("wuxia", timed=True))
