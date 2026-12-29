"""Timed routes between viewport edges and character slots."""

from typing import Literal, Self

from pydantic import BaseModel, Field, model_validator

Origin = Literal["left", "right", "top", "bottom"]
Arrival = Literal["pass", "slow", "stop"]


class StagePosition(BaseModel):
    x: float = Field(ge=0.05, le=0.95, strict=True)
    depth: float = Field(ge=0, le=1, strict=True)


class EntrancePhase(BaseModel):
    """A physical change identified in the source, before assigning animation timing."""

    kind: Literal["travel", "hold"]
    evidence_text: str = Field(min_length=1)
    facing: Literal["left", "right", "toward_entry", "toward_goal"] | None = None

    def screen_facing(self, origin: Origin | None) -> Literal["left", "right"] | None:
        if self.facing in ("left", "right"):
            return self.facing
        if origin not in ("left", "right") or self.facing is None:
            return None
        if self.facing == "toward_entry":
            return origin
        return "right" if origin == "left" else "left"


class EntranceStep(BaseModel):
    progress: float = Field(ge=0, le=1)
    duration_ms: int = Field(ge=60, le=2000)
    easing: Literal["linear", "ease_in", "ease_out", "ease_in_out"] = "ease_in_out"
    facing: Literal["left", "right"] | None = None
    arrival: Arrival | None = None


class TimedEntrancePhase(EntrancePhase):
    duration_ms: int = Field(ge=60, le=2000)
    easing: Literal["linear", "ease_in", "ease_out", "ease_in_out"] = "ease_in_out"
    # Optional destination along the route for travel beats. Holds inherit the position.
    progress: float | None = Field(default=None, ge=0, le=1)
    arrival: Arrival | None = Field(
        default=None, description="本移动拍落点处的速度意图：通过、减速通过或停稳。"
    )


def directed_steps(phases: list[TimedEntrancePhase], origin: Origin | None) -> list[EntranceStep]:
    """Interpolate unspecified travel landmarks. A stationary actor keeps their position."""
    travel = [p for p in phases if p.kind == "travel"]
    if not travel:
        raise ValueError("入场路线缺少移动拍")
    # The ordered travel beats describe actual displacement. An optional
    # landmark cannot put the actor at the goal before their last movement.
    landmarks = {}
    previous = 0.0
    for i, phase in enumerate(travel[:-1], 1):
        if phase.progress is not None and previous < phase.progress < 1:
            landmarks[i] = previous = phase.progress
    landmarks[len(travel)] = 1.0
    positions = [0.0]
    for index, destination in landmarks.items():
        previous = positions[-1]
        count = index - len(positions) + 1
        positions.extend(
            previous + (destination - previous) * i / count for i in range(1, count + 1)
        )
        positions[-1] = destination
    steps = []
    index = 0
    duration = sum(p.duration_ms for p in phases)
    floor_total = 60 * len(phases)
    for p in phases:
        if p.kind == "travel":
            index += 1
        steps.append(
            EntranceStep(
                progress=positions[index],
                duration_ms=p.duration_ms
                if duration <= 3500
                else 60 + (p.duration_ms - 60) * (3500 - floor_total) // (duration - floor_total),
                easing=p.easing,
                facing=p.screen_facing(origin),
                arrival=p.arrival if p.kind == "travel" else None,
            )
        )
    return steps


def grounded_phases(phases: list[EntrancePhase], sentence: str) -> bool:
    if len(phases) > 6 or not any(p.kind == "travel" for p in phases):
        return False
    offset = 0
    for phase in phases:
        start = sentence.find(phase.evidence_text, offset)
        if start < 0:
            return False
        offset = start + len(phase.evidence_text)
    return True


class EntranceTiming(BaseModel):
    steps: list[EntranceStep] = Field(min_length=1, max_length=6)

    @model_validator(mode="after")
    def complete_route(self) -> Self:
        progress = [step.progress for step in self.steps]
        if progress != sorted(progress) or progress[-1] != 1:
            raise ValueError("路线进度必须单调递增或原地停留，最后到达 1")
        if sum(step.duration_ms for step in self.steps) > 3500:
            raise ValueError("单次路线超过 3500 毫秒")
        return self


class Entrance(EntranceTiming):
    origin: Origin
    arc: bool = False


class Departure(EntranceTiming):
    """Progress runs from the actor's current slot to the requested viewport edge."""

    destination: Origin
    arc: bool = False


class DirectedDeparture(BaseModel):
    destination: Origin
    arc: bool = False
    phases: list[TimedEntrancePhase] = Field(min_length=1, max_length=6)

    @model_validator(mode="after")
    def requires_travel(self) -> Self:
        if not any(p.kind == "travel" for p in self.phases):
            raise ValueError("退场路线缺少移动拍")
        return self

    def to_route(self) -> Departure:
        # directed_steps interprets relative facing from the starting side.
        start_side = self.destination
        if start_side in ("left", "right"):
            start_side = "right" if start_side == "left" else "left"
        return Departure(
            destination=self.destination,
            arc=self.arc,
            steps=directed_steps(self.phases, start_side),
        )


def time_phases(
    phases: list[EntrancePhase], pace: EntranceStep, origin: Origin
) -> list[EntranceStep]:
    """Give grounded phases default timing when there is no usable director timing."""
    travels = sum(phase.kind == "travel" for phase in phases)
    if not travels or len(phases) > 6:
        return [pace]
    steps = []
    progress = 0
    for phase in phases:
        if phase.kind == "travel":
            progress += 1
        steps.append(
            EntranceStep(
                progress=progress / travels,
                duration_ms=max(120, round(pace.duration_ms / travels))
                if phase.kind == "travel"
                else 300,
                easing=pace.easing if phase.kind == "travel" else "linear",
                facing=phase.screen_facing(origin),
            )
        )
    return steps


def covers_phases(
    steps: list[EntranceStep], phases: list[EntrancePhase], origin: Origin | None
) -> bool:
    """Allow timing subdivisions within each grounded move or hold."""
    if not phases:
        return True
    index, previous = 0, 0.0
    facing = {"left": "right", "right": "left"}.get(origin or "")
    for step in steps:
        facing = step.facing or facing
        kind = "travel" if step.progress > previous else "hold"
        previous = step.progress
        if (
            index < len(phases)
            and kind == phases[index].kind
            and phases[index].screen_facing(origin) in (None, facing)
        ):
            index += 1
        elif (
            index == 0
            or kind != phases[index - 1].kind
            or phases[index - 1].screen_facing(origin) not in (None, facing)
        ):
            return False
    return index == len(phases)


def default_timing(expression: str | None, action: str) -> EntranceStep:
    if action == "rush_in" or expression == "angry":
        return EntranceStep(progress=1, duration_ms=360, easing="ease_out")
    if expression in {"sad", "bitter", "afraid", "shy", "hurt", "gloomy"}:
        return EntranceStep(progress=1, duration_ms=820, easing="ease_in_out")
    return EntranceStep(progress=1, duration_ms=550, easing="ease_in_out")
