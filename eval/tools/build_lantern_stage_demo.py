"""Build an original three-character demo for timed Godot stage moves."""

from hashlib import sha256
from itertools import count
from pathlib import Path
from shutil import copyfile

from n2s.core.io import atomic_write_json
from n2s.core.models import (
    AssetGeneratorInfo,
    AssetsFile,
    CommandBlock,
    CommandKind,
    LicenseEntry,
    LicensesFile,
    TransitionSpec,
)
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
from n2s.resolvers.sprite_bank import measure_png_sprite_metrics
from n2s.stages.det.s8_assemble import assemble_package

ROOT = Path(__file__).resolve().parents[2]
TITLE = "灯坊试灯"
KEEPER = "char_ji_yan"
MAKER = "char_lu_zhi"
KITEMAKER = "char_meng_zhou"


def _apply_art(package_dir: Path, art_dir: Path, *, portrait_dir: Path | None = None) -> None:
    assets_path = package_dir / "story" / "assets.json"
    licenses_path = package_dir / "licenses" / "assets.json"
    assets = AssetsFile.model_validate_json(assets_path.read_bytes())
    licenses = LicensesFile.model_validate_json(licenses_path.read_bytes())
    used_art = False
    for asset in assets.assets:
        request = asset.request
        if asset.kind == "portrait" and request.character:
            name = request.character.removeprefix("char_")
            source = (portrait_dir or art_dir) / f"{name}_{request.expression or 'neutral'}.png"
        elif asset.kind == "background":
            source = art_dir / "courtyard.png"
        else:
            continue
        if not source.is_file():
            continue
        target = package_dir / asset.file
        copyfile(source, target)
        payload = target.read_bytes()
        asset.sha256 = sha256(payload).hexdigest()
        if asset.kind == "portrait":
            metrics = measure_png_sprite_metrics(payload)
            asset.extensions.pop("sprite_metrics", None)
            if metrics is not None:
                asset.extensions["sprite_metrics"] = metrics.to_dict()
        asset.license_ref = "lic_lantern_demo_art"
        asset.resolver = "generated"
        used_art = True
    if used_art:
        licenses.licenses["lic_lantern_demo_art"] = LicenseEntry(
            spdx="NOASSERTION",
            generator=AssetGeneratorInfo(model="ImageGen", workflow="original lantern demo art"),
            terms_note="Original images generated for this private evaluation.",
        )
        atomic_write_json(assets_path, assets)
        atomic_write_json(licenses_path, licenses)


def build_demo(out_dir: Path, art_dir: Path) -> None:
    characters = [
        EntityCharacter(
            id=KEEPER, display_name="纪砚", name_color="#78A4CC", expressions=["neutral", "awkward"]
        ),
        EntityCharacter(id=MAKER, display_name="陆枝", name_color="#E7B85D"),
        EntityCharacter(id=KITEMAKER, display_name="孟舟", name_color="#8BAE9B"),
    ]
    location = EntityLocation(id="loc_lantern_yard", display_name="灯坊小院")
    lines = [
        (KEEPER, "灯线又打结了。等我把这一截拆了重穿。"),
        (MAKER, "纪砚，先看左边。这盏鱼灯的尾巴能摆。"),
        (KITEMAKER, "右边这盏会转！借你一眼，就一眼。"),
        (KEEPER, "别同时晃。让我先看清你们各接了哪根线。"),
        (MAKER, "听这边。鱼尾摆一下，铃就响一下。"),
        (KITEMAKER, "再看这边。我的灯转一圈，铃才响。"),
        (KEEPER, "灯没数清，两个人倒是换了三回边。"),
        (MAKER, "好，灯放下。你说该先接哪根线？"),
        (KEEPER, "先接提线。接完了，一人试一次。"),
        (MAKER, "哎，等一下。提线一松，鱼头怎么朝地上扎了？"),
        (KEEPER, "先托住。今晚街坊循着这条鱼找灯坊，挂出去可不能让它一路点头。"),
        (KITEMAKER, "我去拿竹撑。旧料架上还有半根，削薄了正好能用。"),
        (MAKER, "线结是我换的。我嫌它转得慢，偷偷多绕了两圈。"),
        (KEEPER, "我也缠反过，拆开就好。你往前一步，替我托着鱼尾。"),
        (MAKER, "托住了。再偏一点，你的袖子也要给我绑进去了。"),
        (KITEMAKER, "竹撑来了。你们两个别动，给我留只手的地方。"),
        (KEEPER, "孟舟往里半步。陆枝往外让一让，等我数到三再松手。"),
        (MAKER, "一、二……纪师傅，你的手怎么也跟着抖？"),
        (KEEPER, "你先把踩住的线挪开。好，三。"),
        (KITEMAKER, "稳了。你瞧，鱼尾还能摆。要不试试它能转多快？"),
        (MAKER, "你站着。再把线拽断，你一个人接到天亮。"),
        (KEEPER, "把它挂到门口吧。今晚谁先认出是条鱼，就算我们赢。"),
        (KITEMAKER, "那我来提灯。两位跟着我，路上谁都别换边。"),
        (MAKER, "你先分清哪边是门。"),
    ]
    doc = ingest_text("\n".join(f"“{line}”" for _, line in lines), source_name=f"{TITLE}.txt")
    annotations = [
        SegmentAnnotation(
            segment_id=seg.id,
            block_type="dialogue",
            speaker=who,
            expression="awkward" if i == 6 else "neutral",
        )
        for i, (seg, (who, _)) in enumerate(zip(doc.segments, lines, strict=True))
    ]
    scene = ScenePlan(
        scene_key=doc.paragraphs[0].id,
        chapter_id=doc.chapters[0].id,
        start_paragraph=doc.paragraphs[0].id,
        end_paragraph=doc.paragraphs[-1].id,
        title=TITLE,
        location_id=location.id,
        time_of_day="dusk",
        characters_present=[c.id for c in characters],
    )

    block_ids = count()

    def command(
        kind: CommandKind,
        who: str,
        *,
        slot: str | None = None,
        face: str | None = None,
        seconds: float = 0.0,
        pause: float = 0.0,
        **fields: str,
    ) -> CommandBlock:
        return CommandBlock(
            id=f"b_lantern_motion_{next(block_ids):02}",
            command=kind,
            character=who,
            position=slot if kind == "show" else None,
            to_position=slot if kind in ("move", "hide") else None,
            facing=face,
            transition=TransitionSpec(type="slide" if seconds else "instant", duration=seconds)
            if kind in ("show", "move", "hide")
            else None,
            extensions={"n2s.stage_pause": pause} if pause else {},
            **fields,
        )

    initial = [command("show", KEEPER, slot="M", face="right", expression="neutral")]
    commands = {
        annotations[1].segment_id: [
            command(
                "show",
                MAKER,
                slot="L2",
                face="right",
                seconds=0.50,
                pause=0.52,
                from_position="SL",
                expression="neutral",
            ),
            command("move", KEEPER, slot="M", face="left"),
        ],
        annotations[2].segment_id: [
            command(
                "show",
                KITEMAKER,
                slot="R2",
                face="left",
                seconds=0.46,
                pause=0.48,
                from_position="SR",
                expression="neutral",
            ),
            command("move", KEEPER, slot="M", face="right"),
        ],
        annotations[4].segment_id: [
            command("move", KEEPER, slot="M", face="left"),
            command("move", MAKER, slot="L1", seconds=0.22, pause=0.24),
        ],
        annotations[5].segment_id: [
            command("move", MAKER, slot="L2", seconds=0.22),
            command("move", KEEPER, slot="M", face="right"),
            command("move", KITEMAKER, slot="R1", seconds=0.22, pause=0.24),
        ],
    }
    swaps = [command("move", KITEMAKER, slot="R2", seconds=0.20, pause=0.22)]
    for maker_slot, kite_slot, maker_face, kite_face in (
        ("R2", "L2", "left", "right"),
        ("L2", "R2", "right", "left"),
        ("R2", "L2", "left", "right"),
    ):
        swaps.extend(
            [
                command("move", MAKER, slot=maker_slot, face=maker_face, seconds=0.22),
                command(
                    "move", KITEMAKER, slot=kite_slot, face=kite_face, seconds=0.22, pause=0.24
                ),
            ]
        )
    swaps.extend(
        [
            command("expression", KEEPER, expression="awkward"),
            command("move", KEEPER, slot="M", face="left", pause=0.28),
            command("move", KEEPER, slot="M", face="right", pause=0.28),
        ]
    )
    commands[annotations[6].segment_id] = swaps
    commands.update(
        {
            annotations[9].segment_id: [
                command("move", MAKER, slot="R1", seconds=0.22, pause=0.25),
            ],
            annotations[11].segment_id: [
                command("move", KEEPER, slot="M", face="left"),
            ],
            annotations[12].segment_id: [
                command("hide", KITEMAKER, slot="SL", seconds=0.44, pause=0.46),
                command("move", KEEPER, slot="M", face="right"),
            ],
            annotations[14].segment_id: [
                command("act", MAKER, action="step_forward", pause=0.25),
            ],
            annotations[15].segment_id: [
                command(
                    "show",
                    KITEMAKER,
                    slot="L2",
                    face="right",
                    seconds=0.42,
                    pause=0.45,
                    from_position="SL",
                    expression="neutral",
                ),
                command("move", KEEPER, slot="M", face="left"),
            ],
            annotations[17].segment_id: [
                command("move", MAKER, slot="R2", seconds=0.28),
                command("move", KITEMAKER, slot="L1", seconds=0.28, pause=0.31),
                command("move", KEEPER, slot="M", face="right"),
            ],
            annotations[19].segment_id: [
                command("act", KEEPER, action="nod", pause=0.34),
                command("move", KITEMAKER, slot="L2", seconds=0.25, pause=0.28),
            ],
            annotations[20].segment_id: [
                command("act", MAKER, action="shake_head", pause=0.18),
            ],
            annotations[23].segment_id: [
                command("move", KITEMAKER, slot="L3", seconds=0.30, pause=0.33),
                command("move", KEEPER, slot="M", face="left"),
            ],
        }
    )
    staging = StagedScenePlan(
        scene_key=scene.scene_key, initial_commands=initial, commands_by_segment=commands
    )
    assemble_package(
        doc,
        EntityTable(characters=characters, locations=[location]),
        ScenePlanDocument(scenes=[scene]),
        SceneAnnotationsDocument(annotations=annotations),
        out_dir,
        staged_doc=StagedScenesDocument(scenes=[staging]),
        title=TITLE,
        license_spdx="CC0-1.0",
        resolver_chain=("placeholder",),
    )
    _apply_art(out_dir, art_dir)


if __name__ == "__main__":
    package_dir = ROOT / "build" / "lantern-stage-demo"
    build_demo(package_dir, ROOT / "build" / "lantern-stage-art")
    print(package_dir)
