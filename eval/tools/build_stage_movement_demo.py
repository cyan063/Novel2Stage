"""Build the seven-slot movement demo with the offline StoryPackage pipeline."""

from pathlib import Path

from n2s.core.models import CommandBlock, TransitionSpec
from n2s.core.models_internal import (
    EntityCharacter,
    EntityLocation,
    EntityTable,
    SceneAnnotationsDocument,
    ScenePlan,
    ScenePlanDocument,
    SegmentAnnotation,
    StagedScenePlan,
    StagedScenesDocument,
)
from n2s.ingest import ingest_text
from n2s.stages.det.s8_assemble import assemble_package

ROOT = Path(__file__).resolve().parents[2]
TITLE = "门前止步 · 七槽动作演示"


def build_demo(out_dir: Path) -> None:
    traveler = EntityCharacter(id="char_traveler", display_name="来客", name_color="#4F9ED9")
    guard = EntityCharacter(id="char_guard", display_name="守门人", name_color="#D89B4D")
    witness = EntityCharacter(id="char_witness", display_name="同伴", name_color="#72BB8A")
    gate = EntityLocation(id="loc_gate", display_name="驿馆门前")
    lines = [
        (traveler.id, "我来取寄放的行李。"),
        (guard.id, "已经闭门了。"),
        (witness.id, "等等，我认得他。"),
        (guard.id, "且慢。把凭帖拿出来。"),
        (traveler.id, "好，我退一步。"),
        (guard.id, "你先回馆里。这里我来处理。"),
        (traveler.id, "凭帖在这儿。"),
        (guard.id, "看清楚了。请从旁边那道门进。"),
    ]
    doc = ingest_text("\n".join(f"“{line}”" for _, line in lines), source_name=f"{TITLE}.txt")
    annotations = [
        SegmentAnnotation(segment_id=seg.id, block_type="dialogue", speaker=speaker)
        for seg, (speaker, _) in zip(doc.segments, lines, strict=True)
    ]
    segments = [ann.segment_id for ann in annotations]
    plan = ScenePlan(
        scene_key=doc.paragraphs[0].id,
        chapter_id=doc.chapters[0].id,
        start_paragraph=doc.paragraphs[0].id,
        end_paragraph=doc.paragraphs[-1].id,
        title="拦路",
        location_id=gate.id,
        time_of_day="dusk",
        characters_present=[traveler.id, guard.id, witness.id],
    )
    staging = StagedScenePlan(
        scene_key=plan.scene_key,
        initial_commands=[
            CommandBlock(
                id=f"b_demo_{character.id}",
                command="show",
                character=character.id,
                position=position,
                facing=facing,
                expression="neutral",
                transition=TransitionSpec(type="instant", duration=0.0),
            )
            for character, position, facing in (
                (traveler, "L1", "right"),
                (guard, "R1", "left"),
            )
        ],
        commands_by_segment={
            segments[2]: [
                CommandBlock(
                    id="b_demo_witness_enter",
                    command="show",
                    character=witness.id,
                    position="L3",
                    from_position="SL",
                    facing="right",
                    expression="neutral",
                    transition=TransitionSpec(type="slide", duration=0.45),
                ),
            ],
            segments[3]: [
                CommandBlock(
                    id="b_demo_guard_blocks",
                    command="move",
                    character=guard.id,
                    to_position="M",
                    facing="left",
                    transition=TransitionSpec(type="slide", duration=0.48),
                ),
            ],
            segments[4]: [
                CommandBlock(
                    id="b_demo_traveler_steps_back",
                    command="act",
                    character=traveler.id,
                    action="step_back",
                ),
            ],
            segments[6]: [
                CommandBlock(
                    id="b_demo_witness_exit",
                    command="hide",
                    character=witness.id,
                    to_position="SL",
                    transition=TransitionSpec(type="slide", duration=0.36),
                ),
            ],
            segments[7]: [
                CommandBlock(
                    id="b_demo_traveler_yields",
                    command="move",
                    character=traveler.id,
                    to_position="L2",
                    transition=TransitionSpec(type="slide", duration=0.38),
                ),
            ],
        },
    )
    assemble_package(
        doc,
        EntityTable(characters=[traveler, guard, witness], locations=[gate]),
        ScenePlanDocument(scenes=[plan]),
        SceneAnnotationsDocument(annotations=annotations),
        out_dir,
        staged_doc=StagedScenesDocument(scenes=[staging]),
        title=TITLE,
        license_spdx="CC0-1.0",
        resolver_chain=("placeholder",),
    )


if __name__ == "__main__":
    package_dir = ROOT / "build" / "stage-movement-demo"
    build_demo(package_dir)
    print(package_dir)
