"""受限词表（``spec/vocab/*.json``）加载与校验模型（设计文档 5.5.2 与 6.1 节）。"""

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

SUPPORTED_VOCAB_VERSION = "0.1.0"


class EffectParamSpec(BaseModel):
    """特效参数约束定义。"""

    type: Literal["number", "integer", "enum", "character_ref", "string", "boolean"]
    min: float | int | None = None
    max: float | int | None = None
    values: list[str] | None = None
    default: Any = None


class EffectSpec(BaseModel):
    """单个特效词表项定义。"""

    kind: Literal["persistent", "instant"]
    label: str = ""
    category: str = ""
    cues: list[str] = Field(default_factory=list)
    params: dict[str, EffectParamSpec] = Field(default_factory=dict)
    fallback: str | None = None
    max_per_scene: int | None = None
    min_interval_blocks: int | None = None


class DensitySpec(BaseModel):
    """特效密度约束。"""

    max_instant_per_10_blocks: int = 2


class Vocab(BaseModel):
    """内存中汇总的受限词表集合。"""

    version: str = SUPPORTED_VOCAB_VERSION
    expressions: set[str]
    actions: set[str]
    deliveries: set[str]
    timelines: set[str]
    moods: set[str]
    time_of_day: set[str]
    weather: set[str]
    music_tags: set[str]
    sfx_tags: set[str]
    transitions: set[str]
    positions: set[str]
    effects: dict[str, EffectSpec]
    density: DensitySpec = Field(default_factory=DensitySpec)

    def effect_genres(self) -> set[str]:
        return {e.category for e in self.effects.values()} - {
            "",
            "自然环境",
            "情绪表现",
            "镜头与转场",
        }


def default_vocab_dir() -> Path:
    """定位仓库根目录下的 ``spec/vocab``。"""
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "spec" / "vocab"
        if candidate.is_dir():
            return candidate
    raise FileNotFoundError("Cannot locate spec/vocab directory")


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def load_vocab(
    version: str | None = None,
    vocab_dir: Path | None = None,
    *,
    extra_vocab: dict[str, Any] | Path | None = None,
) -> Vocab:
    """加载受限词表并校验版本号。"""
    target_version = version or SUPPORTED_VOCAB_VERSION
    if target_version != SUPPORTED_VOCAB_VERSION:
        raise ValueError(
            f"Unsupported vocab version {target_version!r}; supported: {SUPPORTED_VOCAB_VERSION!r}"
        )
    directory = vocab_dir or default_vocab_dir()

    expressions_data = _read_json(directory / "expressions.json")
    actions_data = _read_json(directory / "actions.json")
    deliveries_data = _read_json(directory / "deliveries.json")
    timelines_data = _read_json(directory / "timelines.json")
    moods_data = _read_json(directory / "moods.json")
    time_weather_data = _read_json(directory / "time_weather.json")
    music_data = _read_json(directory / "music_tags.json")
    sfx_data = _read_json(directory / "sfx_tags.json")
    trans_pos_data = _read_json(directory / "transitions_positions.json")
    effects_data = _read_json(directory / "effects.json")

    effects = {
        name: EffectSpec.model_validate(spec)
        for name, spec in effects_data.get("effects", {}).items()
    }
    density = DensitySpec.model_validate(effects_data.get("density", {}))

    voc = Vocab(
        version=target_version,
        expressions=set(expressions_data["expressions"]),
        actions=set(actions_data["actions"]),
        deliveries=set(deliveries_data["deliveries"]),
        timelines=set(timelines_data["timelines"]),
        moods=set(moods_data["moods"]),
        time_of_day=set(time_weather_data["time_of_day"]),
        weather=set(time_weather_data["weather"]),
        music_tags=set(music_data["music_tags"]),
        sfx_tags=set(sfx_data["sfx_tags"]),
        transitions=set(trans_pos_data["transitions"]),
        positions=set(trans_pos_data["positions"]),
        effects=effects,
        density=density,
    )
    if extra_vocab is not None:
        ext_data = (
            _read_json(extra_vocab)
            if isinstance(extra_vocab, Path) and extra_vocab.is_file()
            else (extra_vocab if isinstance(extra_vocab, dict) else {})
        )
        for set_field in (
            "expressions",
            "actions",
            "deliveries",
            "timelines",
            "moods",
            "time_of_day",
            "weather",
            "music_tags",
            "sfx_tags",
            "transitions",
            "positions",
        ):
            items = ext_data.get(set_field)
            if isinstance(items, (list, set, tuple)):
                getattr(voc, set_field).update(str(x) for x in items if str(x).strip())
        ext_effects = ext_data.get("effects")
        if isinstance(ext_effects, dict):
            for eff_name, eff_spec in ext_effects.items():
                voc.effects[str(eff_name)] = EffectSpec.model_validate(eff_spec)
    return voc
