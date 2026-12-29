"""Author choices use paragraph anchors, independent of generated scene numbers."""

from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, Field, RootModel

from n2s.core.loader import save_package
from n2s.core.models import StoryPackage
from n2s.core.models_internal import EntityCharacter
from n2s.core.stage_state import StageSnapshot, present_line_focus
from n2s.pipeline.workspace import Workspace
from n2s.resolvers.local_library import AssetMatchContext, ResolverChain
from n2s.stages.det.assembly_assets import AssemblyAssets

Variant = Annotated[str, Field(pattern=r"^[\w-]{1,64}$")]


class Wardrobe(BaseModel):
    labels: dict[Variant, str] = Field(default_factory=dict)
    scenes: dict[str, Variant] = Field(default_factory=dict)
    removed: dict[Variant, Variant] = Field(default_factory=dict)

    def label(self, variant: str) -> str:
        return self.labels.get(
            variant, "常服" if variant == "default" else variant.removeprefix("outfit_")
        )

    def resolve(self, anchor: str, original: str) -> str:
        selected = self.scenes.get(anchor, original)
        return self.removed.get(selected, selected)


class Outfits(RootModel[dict[str, Wardrobe]]):
    @classmethod
    def read(cls, root: Path) -> "Outfits":
        path = root / "outfits.json"
        return cls.model_validate_json(path.read_bytes()) if path.exists() else cls({})


def _source_position(anchor: str) -> tuple[int, int] | None:
    paragraph, _, segment = anchor.removeprefix("p_").partition(".s")
    if paragraph.isdecimal() and (not segment or segment.isdecimal()):
        return int(paragraph), int(segment or 0)
    return None


def cg_outfits(pkg: StoryPackage) -> dict[str, dict[str, str]]:
    """Bind references at the actual cue, including legacy packages with only asset tags."""
    tags = {a.id: a.request.tags for a in pkg.assets if a.kind == "cg"}
    if not tags:
        return {}
    reveals = {
        c.id: _source_position(c.first_named_segment_id or "")
        for c in pkg.characters
        if c.first_named_segment_id or c.default_anonymous_label not in (None, "", c.display_name)
    }
    choices = {}
    for scene in pkg.scenes.values():
        stage = StageSnapshot()
        # Attribution-only segments may have been absorbed into a later dialogue block.
        position = _source_position(scene.source_span.from_)
        for block in scene.blocks:
            if block.type != "command":
                if block.type in ("dialogue", "thought"):
                    present_line_focus(block, block.speaker, stage)
                if refs := getattr(block, "source_refs", None):
                    position = _source_position(refs[-1].segment)
                continue
            stage.apply_command(block, set())
            if block.command != "background" or block.asset not in tags:
                continue
            members = block.extensions.get("n2s.cg_characters", tags[block.asset])
            if not isinstance(members, list):
                members = []
            cast = {
                cid: scene.character_variants.get(cid, state.variant or "default")
                for cid in members
                if isinstance(cid, str)
                and (cid not in reveals or (position and reveals[cid] and reveals[cid] <= position))
                and (state := stage.on_stage.get(cid))
                and state.visible
                and not state.anonymous
            }
            # One shared illustration cannot take two incompatible costume references.
            prior = choices.get(block.asset, cast)
            choices[block.asset] = {c: v for c, v in prior.items() if cast.get(c) == v}
    return choices


def apply_outfits(ws: Workspace, pkg: StoryPackage, outfits: Outfits) -> None:
    """Patch only the compiled costume choices, leaving authored text and blocking intact."""
    if not any(w.scenes or w.removed for w in outfits.root.values()):
        return
    requests = {}
    variants = {a.id: a.request.variant or "default" for a in pkg.assets if a.kind == "portrait"}
    unused = set()
    chain = ResolverChain(
        chain=ws.resolver_chain or ["local_library", "placeholder"],
        library_dirs=ws.library_dirs or [],
        min_score=ws.min_score,
        pin=ws.pin,
        context=AssetMatchContext.from_entities(pkg),
    )
    for person in pkg.characters:
        cid = person.id
        wardrobe = outfits.root.get(cid)
        if not wardrobe or not (wardrobe.scenes or wardrobe.removed):
            continue
        used = set()
        needed = set()
        previous = set()
        actor = EntityCharacter.model_validate(person.model_dump())
        for variant, label in wardrobe.labels.items():
            actor.variant_prompts.setdefault(variant, label)
        assets = AssemblyAssets({cid: actor}, {}, chain, ())
        for scene in pkg.scenes.values():
            anchor = scene.source_span.from_
            old = scene.character_variants.get(cid, "default")
            vid = wardrobe.resolve(anchor, old)
            assigned = anchor in wardrobe.scenes or vid != old
            active = cid in scene.character_variants
            expressions = {"neutral"}
            anonymous = False
            for block in scene.blocks:
                if block.type == "command":
                    if cid in block.extensions.get("n2s.cg_characters", []):
                        active = True
                    if (
                        block.character != cid
                        or block.backstage
                        or block.command not in ("show", "expression")
                    ):
                        continue
                    if block.command == "show":
                        anonymous = bool(block.extensions.get("n2s.anonymous"))
                    if anonymous:
                        needed.add(("default", block.expression or "neutral"))
                        continue
                    active = True
                    if assigned:
                        block.variant = vid
                    elif block.variant:
                        used.add(block.variant)
                        needed.add((block.variant, block.expression or "neutral"))
                elif (getattr(block, "speaker", None) or getattr(block, "actor", None)) == cid:
                    active = True
                else:
                    continue
                expressions.add(block.expression or "neutral")
            if not active:
                continue
            used.add(vid)
            needed.update((vid, expr) for expr in expressions)
            if assigned:
                previous.add(old)
                scene.character_variants[cid] = vid
                for expr in sorted(expressions):
                    key = expr if vid == "default" else f"{vid}.{expr}"
                    if variants.get(person.asset_ids.get(key, "")) != vid:
                        assets.portrait(actor, vid, expr)
        person.variants = list(
            dict.fromkeys(
                v
                for v in [*person.variants, *wardrobe.labels, *sorted(used)]
                if v not in wardrobe.removed
            )
        )
        for v in wardrobe.removed:
            person.variant_prompts.pop(v, None)
        for key, aid in assets.portraits[cid].items():
            if "." in key or aid == f"ch.{cid}.{key}":
                person.asset_ids[key] = aid
        requests.update(assets.requests)
        for asset in pkg.assets:
            req = asset.request
            if asset.kind != "portrait" or req.character != cid:
                continue
            variant = req.variant or "default"
            if variant in wardrobe.removed or (
                variant in previous
                and (variant, req.expression) not in needed
                and (
                    variant != "default"
                    or req.expression not in ("neutral", person.default_expression)
                )
            ):
                unused.add(asset.id)
        person.asset_ids = {k: v for k, v in person.asset_ids.items() if v not in unused}

    existing = {a.id for a in pkg.assets}
    for key in existing:
        requests.pop(key, None)
    if requests:
        resolved, licenses, issues = chain.resolve_all(requests, pkg.root, preserved=pkg.assets)
        for issue in issues:
            if issue.code in ("RESOLVER_FAILED", "LIBRARY_MANIFEST_INVALID"):
                raise ValueError(issue.message)
        pkg.assets.extend(resolved)
        pkg.licenses.update(licenses)
    if unused:
        referenced = {aid for c in pkg.characters for aid in c.asset_ids.values()}
        pkg.assets = [a for a in pkg.assets if a.id not in unused or a.id in referenced]
        kept = {a.license_ref for a in pkg.assets}
        pkg.licenses = {k: v for k, v in pkg.licenses.items() if k in kept}
    save_package(pkg, pkg.root)
