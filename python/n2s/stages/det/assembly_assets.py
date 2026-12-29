"""Collect package assets and portrait variants and resolve them for publication."""

from pathlib import Path

from n2s.core.ids import audio_variant
from n2s.core.library_convention import portrait_prompt
from n2s.core.models import AssetEntry, AssetRequest, LicenseEntry
from n2s.core.models_internal import (
    EntityCharacter,
    EntityTable,
    Issue,
)
from n2s.resolvers.local_library import ResolverChain


def _bg_asset_id(loc_id: str, tod: str, weather: str) -> str:
    if weather not in ("clear", "overcast", "unknown"):
        return f"bg.{loc_id}.{tod}.{weather}"
    return f"bg.{loc_id}.{tod}"


def _portrait_asset_id(char_id: str, variant: str | None, expr: str) -> str:
    if variant and variant != "default":
        return f"ch.{char_id}.{variant}.{expr}"
    return f"ch.{char_id}.{expr}"


class AssemblyAssets:
    def __init__(
        self,
        characters: dict[str, EntityCharacter],
        overrides: dict[str, str],
        chain: ResolverChain,
        music_tags: tuple[str, ...],
    ) -> None:
        self.chain = chain
        self.music_tags = music_tags
        self.audio_counts: dict[str, int] = {}
        self.sfx_played: dict[str, int] = {}
        self.characters = characters
        self.overrides = overrides
        self._redirected = set(overrides) | set(overrides.values())
        self.requests: dict[str, tuple[AssetRequest, str]] = {}
        self.portraits: dict[str, dict[str, str]] = {cid: {} for cid in characters}

    def background(self, loc_id: str, tod: str, weather: str, explicit: str | None) -> str:
        base = _bg_asset_id(loc_id, tod, weather)
        asset = explicit or self.overrides.get(base, base)
        # A shared slot belongs to its own scene, regardless of compile order.
        if asset == base:
            self._redirected.discard(asset)
        if asset == base or asset not in self.requests:
            self.requests[asset] = (
                AssetRequest(kind="background", location=loc_id, time_of_day=tod, weather=weather),
                "#404854",
            )
        return asset

    def _rotate(self, base: str, req: AssetRequest, number: int) -> str:
        if base not in self.audio_counts:
            self.audio_counts[base] = 1
            for library in (self.chain.local_library, self.chain.bundled.get(req.kind)):
                if library and (matches := library.best_matches(base, req)):
                    if matches[0][1] >= 0.9:
                        self.audio_counts[base] = len(matches)
                    break
        index = number % self.audio_counts[base]
        return f"{base}.v{index + 1}" if index else base

    def sfx(self, tag: str) -> str:
        base = f"sfx.{tag}"
        asset = self.overrides.get(base, base)
        if asset.startswith("sfx."):
            tag = audio_variant(asset)[0].removeprefix("sfx.")
        req = AssetRequest(kind="sfx", tag=tag)
        if base not in self.overrides and "local_library" in self.chain.chain_names:
            number = self.sfx_played.get(base, 0)
            asset = self._rotate(base, req, number)
            self.sfx_played[base] = number + 1
        self.requests[asset] = (req, "#000000")
        return asset

    def music(self, tag: str, chapter: str, explicit: str | None = None) -> str | None:
        base = f"bgm.{tag}"
        asset = explicit or self.overrides.get(base, base)
        if asset == "bgm.silence":
            return None
        if asset.startswith("bgm."):
            tag = audio_variant(asset)[0].removeprefix("bgm.")
        req = AssetRequest(kind="bgm", tag=tag, tags=list(self.music_tags))
        if (
            not explicit
            and base not in self.overrides
            and "local_library" in self.chain.chain_names
        ):
            # Use the original chapter number even when building a single-chapter preview.
            number = chapter.removeprefix("ch_")
            asset = self._rotate(base, req, int(number) - 1 if number.isdecimal() else 0)
        self.requests[asset] = (req, "#000000")
        return asset

    def portrait(
        self, c_obj: EntityCharacter, var: str | None, expr: str, *, action: str | None = None
    ) -> str:
        eff_var = var or "default"
        source = c_obj.portrait_source_id
        if (
            source
            and source != c_obj.id
            and source in self.characters
            and _portrait_asset_id(c_obj.id, var, expr) not in self.overrides
            and self.characters[source].portrait_source_id in (None, source)
        ):
            pid = self.portrait(self.characters[source], var, expr, action=action)
            links = self.portraits.setdefault(c_obj.id, {})
            links[f"{var}.{expr}" if var and var != "default" else expr] = pid
            links.setdefault(expr, pid)
            if expr not in c_obj.expressions:
                c_obj.expressions.append(expr)
            return pid
        base_expr = c_obj.default_expression or "neutral"
        default_base_pid = _portrait_asset_id(c_obj.id, var, base_expr)
        base_pid = self.overrides.get(default_base_pid, default_base_pid)

        default_pid = _portrait_asset_id(c_obj.id, var, expr)
        pid = self.overrides.get(default_pid, default_pid)

        var_prompt = portrait_prompt(
            c_obj.appearance_anchors,
            eff_var,
            c_obj.variant_prompts.get(eff_var),
            default_description=c_obj.description or c_obj.display_name,
        )
        sparse_act = action if (action and action != "none") else None
        existing = self.requests.get(pid)
        keep_act = sparse_act or (existing[0].action if existing else None)

        self.requests[pid] = (
            AssetRequest(
                kind="portrait",
                character=c_obj.id,
                variant=var,
                expression=expr,
                action=keep_act,
                tags=list(c_obj.style_tags),
                prompt_hint=var_prompt,
                base_asset_id=None if pid == base_pid else base_pid,
            ),
            c_obj.name_color,
        )
        links = self.portraits.setdefault(c_obj.id, {})
        if var and var != "default":
            links[f"{var}.{expr}"] = pid
            links.setdefault(expr, pid)
        else:
            links[expr] = pid
        if expr not in c_obj.expressions:
            c_obj.expressions.append(expr)
        return pid

    def complete_cast(
        self, entities: EntityTable, chapter_ids: set[str] | None, cumulative: bool
    ) -> None:
        for c in entities.characters if chapter_ids is None or cumulative else ():
            if c.id in ("char_unknown", "char_crowd", "char_narrator"):
                continue
            if not self.portraits.get(c.id):
                self.portrait(c, None, "neutral" if cumulative else c.default_expression)

        if cumulative:
            portrait_slots = {
                (request.character, request.variant)
                for request, _ in self.requests.values()
                if request.kind == "portrait"
            }
            for character, variant in sorted(
                portrait_slots, key=lambda slot: (slot[0] or "", slot[1] or "")
            ):
                if character in self.characters:
                    self.portrait(self.characters[character], variant, "neutral")

    def resolve(
        self,
        out_dir: Path,
        *,
        issues: list[Issue] | None,
    ) -> tuple[list[AssetEntry], dict[str, LicenseEntry]]:
        resolved_assets, resolved_licenses, s7_issues = self.chain.resolve_all(
            self.requests,
            out_dir,
            overridden_asset_ids=self._redirected,
        )
        if issues is not None:
            issues.extend(s7_issues)
        return resolved_assets, resolved_licenses
