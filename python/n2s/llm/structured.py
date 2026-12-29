"""Lossless fixes for structured replies from compatible chat endpoints."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, TypeVar, get_args, get_origin

from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)


def _field(model: type[BaseModel], loc: tuple) -> tuple[str, Any]:
    """Only traverse declared fields and list indices. Never log arbitrary map keys."""
    name = ""
    annotation: Any = model
    for part in loc:
        if isinstance(part, int) and get_origin(annotation) is list and get_args(annotation):
            annotation = get_args(annotation)[0]
            name += "[]"
        elif (
            isinstance(annotation, type)
            and issubclass(annotation, BaseModel)
            and part in annotation.model_fields
        ):
            annotation = annotation.model_fields[part].annotation
            name = f"{name}.{part}" if name else part
        else:
            return name or "$", None
        if type(None) in get_args(annotation) and len(get_args(annotation)) == 2:
            annotation = next(t for t in get_args(annotation) if t is not type(None))
    return name or "$", annotation


def invalid_fields(model: type[BaseModel], error: ValueError) -> str:
    if not isinstance(error, ValidationError):
        return "$"
    errors = error.errors(include_url=False, include_input=False, include_context=False)
    return ", ".join(sorted({_field(model, e["loc"])[0] for e in errors})[:8])


def wrap_list(model: type[BaseModel], data: Any) -> dict:
    """A bare array has exactly one possible destination only on a list envelope."""
    if isinstance(data, list) and len(model.model_fields) == 1:
        key, field = next(iter(model.model_fields.items()))
        if get_origin(field.annotation) is list:
            return {key: data}
    if not isinstance(data, dict):
        raise ValueError("expected one JSON object")
    return data


def validate_reply(
    model: type[T], data: dict, encoded: str | None, repair_response: Callable[[dict], bool] | None
) -> tuple[T, bool]:
    """Allow source-grounded fixes from the caller, then revalidate all fields."""
    try:
        return model.model_validate_json(encoded or json.dumps(data, ensure_ascii=False)), False
    except ValidationError as error:
        changed = repair_response(data) if repair_response else False
        for issue in error.errors(include_input=False, include_context=False, include_url=False):
            loc = issue["loc"]
            if not loc or issue["type"] != "literal_error":
                continue
            _, annotation = _field(model, loc)
            if get_origin(annotation) is not Literal:
                continue
            # Before validators can change the shape relative to the wire JSON.
            try:
                parent = data
                for part in loc[:-1]:
                    parent = parent[part]
                value = parent[loc[-1]]
            except (KeyError, IndexError, TypeError):
                continue
            if not isinstance(value, str):
                continue
            choices = [
                x
                for x in get_args(annotation)
                if isinstance(x, str) and x.casefold() == value.strip().casefold()
            ]
            if len(choices) == 1:
                parent[loc[-1]] = choices[0]
                changed = True
        if not changed:
            raise
    return model.model_validate_json(json.dumps(data, ensure_ascii=False)), True


@dataclass
class BatchRepair:
    """Retry only erroneous rows with unique, stable IDs. Revalidate the entire batch."""

    key: str
    original: list[dict]
    indices: list[int]

    @classmethod
    def select(cls, data: dict | None, error: ValueError) -> "BatchRepair | None":
        if not data or len(data) != 1 or not isinstance(error, ValidationError):
            return None
        key, rows = next(iter(data.items()))
        if (
            not isinstance(rows, list)
            or len(rows) < 2
            or not all(isinstance(row, dict) for row in rows)
        ):
            return None
        ids = [row.get("segment_id") for row in rows]
        if not all(isinstance(sid, str) and sid for sid in ids) or len(set(ids)) != len(ids):
            return None
        indices = set()
        for issue in error.errors(include_input=False, include_context=False, include_url=False):
            loc = issue["loc"]
            if (
                len(loc) < 3
                or loc[0] != key
                or type(loc[1]) is not int
                or not 0 <= loc[1] < len(rows)
                or loc[2] == "segment_id"
            ):
                return None
            indices.add(loc[1])
        return cls(key, rows, sorted(indices)) if 0 < len(indices) < len(rows) else None

    def subset(self) -> dict:
        return {self.key: [self.original[i] for i in self.indices]}

    def merge(self, response: dict) -> dict:
        rows = response.get(self.key)
        if not isinstance(rows, list) or not all(
            isinstance(r, dict) and isinstance(r.get("segment_id"), str) for r in rows
        ):
            raise ValueError("expected rows with segment_id")
        by_id = {row["segment_id"]: row for row in rows}
        wanted = {self.original[i]["segment_id"] for i in self.indices}
        if len(by_id) != len(rows) or set(by_id) not in (
            wanted,
            {r["segment_id"] for r in self.original},
        ):
            raise ValueError("missing, duplicate or unexpected segment_id in correction")
        merged = list(self.original)
        for i in self.indices:
            merged[i] = by_id[merged[i]["segment_id"]]
        return {self.key: merged}
