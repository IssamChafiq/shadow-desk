"""Parameter axes: which configurations a study tries.

An axis is one parameter and the values to try for it. The grid of all axes,
or a random draw from it, becomes a list of run configurations that differ from
the base run in those parameters only. A value outside the parameter's bounds
is a mistake in the request. A combination that the strategy refuses (a fast
average slower than the slow one) is a point with an ``error``: it is shown,
and it is not a trial, because nothing was tried.
"""

from __future__ import annotations

import math
import random
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from pydantic import BaseModel, TypeAdapter, ValidationError

from shadowdesk.core.config import RunConfig
from shadowdesk.runs.service import RunSetupError
from shadowdesk.strategies.overlays.sdk import UnknownOverlayError, get_overlay
from shadowdesk.strategies.sdk import (
    Strategy,
    UnknownStrategyError,
    get_strategy,
    setup_problem,
)
from shadowdesk.validation.models import ParamAxis, Scalar

_PATH = re.compile(r"(?:(sleeves|overlays)\.(\d{1,3})\.)?params\.([A-Za-z_]\w*)")


@dataclass(frozen=True)
class Point:
    """One configuration of the grid; ``config`` is ``None`` when it was refused."""

    index: int
    values: dict[str, Scalar]
    config: RunConfig | None
    error: str | None


@dataclass(frozen=True)
class _Target:
    """The strategy or overlay whose parameters an axis changes."""

    part: str  # "" for the run's own strategy, else "sleeves" or "overlays"
    number: int
    model: type[BaseModel]
    strategy: Strategy | None
    base: dict[str, Any]


def _target(config: RunConfig, part: str, number: int) -> _Target | None:
    try:
        if part == "overlays":
            if number >= len(config.overlays):
                return None
            spec = config.overlays[number]
            return _Target(part, number, get_overlay(spec.id).Params, None, spec.params)
        if part == "sleeves":
            sleeves = config.sleeves or []
            if number >= len(sleeves):
                return None
            name, params = sleeves[number].strategy, sleeves[number].params
        else:
            if config.sleeves:
                return None
            name, params = config.strategy, config.params
        strategy = get_strategy(name)
    except (UnknownStrategyError, UnknownOverlayError):
        return None
    return _Target(part, number, strategy.Params, strategy, params)


def _parse(target: _Target, name: str, value: Scalar) -> Any:
    """``value`` as the parameter's model reads it; ``ValueError`` if out of bounds."""
    try:
        parsed = target.model.model_validate({**target.base, name: value})
    except ValidationError as exc:
        own = [e["msg"] for e in exc.errors() if e["loc"] and e["loc"][0] == name]
        if own:
            raise ValueError("; ".join(own)) from exc
    else:
        return parsed.model_dump(mode="json")[name]
    # A rule across parameters refused the pair: read the value on its own.
    info = target.model.model_fields[name]
    kind: Any = info.annotation
    if info.metadata:
        kind = Annotated[(kind, *info.metadata)]
    adapter: TypeAdapter[Any] = TypeAdapter(kind)
    return adapter.dump_python(adapter.validate_python(value), mode="json")


def _axis(config: RunConfig, i: int, axis: ParamAxis) -> tuple[_Target, str, list[Scalar]]:
    field = f"axes.{i}"
    match = _PATH.fullmatch(axis.path)
    target = _target(config, match[1] or "", int(match[2] or 0)) if match else None
    if match is None or target is None or match[3] not in target.model.model_fields:
        raise RunSetupError(field, f"{axis.path} is not a parameter of this run")
    values: list[Scalar] = []
    for raw in axis.values:
        try:
            value = _parse(target, match[3], raw)
        except ValueError as exc:  # pydantic's ValidationError is one
            raise RunSetupError(field, f"{axis.path} = {raw!r}: {exc}") from exc
        if not isinstance(value, Scalar):
            raise RunSetupError(field, f"{axis.path} = {raw!r} is not a single value")
        values.append(value)
    if len({(isinstance(v, bool), v) for v in values}) != len(values):
        raise RunSetupError(field, f"{axis.path}: two values mean the same setting")
    return target, match[3], values


def _point(
    config: RunConfig,
    index: int,
    paths: Sequence[str],
    chosen: Sequence[tuple[_Target, str, Scalar]],
) -> Point:
    values = {path: value for path, (_, _, value) in zip(paths, chosen, strict=True)}
    changed: dict[tuple[str, int], tuple[_Target, dict[str, Any]]] = {}
    for target, name, value in chosen:
        key = (target.part, target.number)
        changed.setdefault(key, (target, dict(target.base)))[1][name] = value
    data = config.model_dump()
    for (part, number), (target, params) in changed.items():
        try:
            parsed = target.model.model_validate(params)
        except ValidationError as exc:
            return Point(index, values, None, "; ".join(e["msg"] for e in exc.errors()))
        if target.strategy is not None:
            problem = setup_problem(target.strategy, parsed)
            if problem is not None:
                return Point(index, values, None, problem)
        if part:
            data[part][number]["params"] = params
        else:
            data["params"] = params
    return Point(index, values, RunConfig.model_validate(data), None)


def expand(
    config: RunConfig,
    axes: Sequence[ParamAxis],
    *,
    method: Literal["grid", "random"],
    max_points: int,
    seed: int,
) -> list[Point]:
    """The configurations to try, in grid order (the first axis varies slowest).

    ``random`` draws distinct grid points with ``seed``, so a study is
    reproducible. Every point tried counts as a trial of the research family.
    """
    parsed = [_axis(config, i, axis) for i, axis in enumerate(axes)]
    size = math.prod(len(values) for _, _, values in parsed)
    if method == "grid":
        if size > max_points:
            raise RunSetupError(
                "axes",
                f"the grid has {size} points, more than the limit of {max_points}: "
                "use fewer values or a random draw",
            )
        drawn: Sequence[int] = range(size)
    else:
        # sampling a range does not build the grid
        drawn = sorted(random.Random(seed).sample(range(size), min(max_points, size)))  # noqa: S311
    points = []
    for index, flat in enumerate(drawn):
        chosen: list[tuple[_Target, str, Scalar]] = []
        for target, name, values in reversed(parsed):
            flat, position = divmod(flat, len(values))
            chosen.append((target, name, values[position]))
        points.append(_point(config, index, [a.path for a in axes], chosen[::-1]))
    return points
