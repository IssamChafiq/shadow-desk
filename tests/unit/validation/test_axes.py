"""Axes turn a base config into the grid of configurations a study tries."""

from __future__ import annotations

import time
from typing import Any

import pytest

from _support.grid import single, stack
from shadowdesk.core.config import RunConfig
from shadowdesk.runs.service import RunSetupError
from shadowdesk.validation.axes import Point, expand
from shadowdesk.validation.models import ParamAxis


def _axis(path: str, *values: Any) -> ParamAxis:
    return ParamAxis(path=path, values=list(values))


def _grid(config: RunConfig, *axes: ParamAxis, **over: Any) -> list[Point]:
    options: dict[str, Any] = {"method": "grid", "max_points": 100, "seed": 0} | over
    return expand(config, axes, **options)


def test_the_first_axis_varies_slowest() -> None:
    base = single()
    points = _grid(base, _axis("params.fast", 3, 4), _axis("params.slow", 20, 30, 40))
    assert [p.index for p in points] == list(range(6))
    assert [tuple(p.values.values()) for p in points[:4]] == [(3, 20), (3, 30), (3, 40), (4, 20)]
    config = points[4].config
    assert config is not None and config.params == {"fast": 4, "slow": 30}
    assert config.model_copy(update={"params": base.params}) == base


def test_values_are_used_as_the_model_reads_them() -> None:
    points = _grid(single(), _axis("params.fast", "5", 6.0))
    assert [p.values["params.fast"] for p in points] == [5, 6]
    assert all(type(p.values["params.fast"]) is int for p in points)
    with pytest.raises(RunSetupError, match="same setting") as error:
        _grid(single(), _axis("params.fast", "5", 5))
    assert error.value.field == "axes.0"


def test_a_refused_combination_is_a_point_with_an_error() -> None:
    points = _grid(single(), _axis("params.fast", 5, 30))
    assert points[0].error is None and points[0].config is not None
    assert points[1].config is None and "shorter" in (points[1].error or "")
    assert points[1].values == {"params.fast": 30}


@pytest.mark.parametrize(
    ("config", "path", "value"),
    [
        (single(), "params.fast", 1),
        (single(), "params.fast", "quick"),
        (single(), "params.nope", 3),
        (single(), "fast", 3),
        (single(), "sleeves.0.params.fast", 3),
        (single(), "overlays.0.params.target_vol", 0.1),
        (stack(), "params.fast", 3),
        (stack(), "sleeves.2.params.fast", 3),
        (stack(), "overlays.1.params.target_vol", 0.1),
        (stack(), "overlays.0.params.target_vol", 3.0),
    ],
)
def test_a_wrong_axis_is_refused(config: RunConfig, path: str, value: Any) -> None:
    with pytest.raises(RunSetupError) as error:
        _grid(config, _axis("params.slow" if not config.sleeves else path, 30), _axis(path, value))
    assert error.value.field.startswith("axes.")


def test_stack_axes_change_sleeves_and_overlays() -> None:
    points = _grid(
        stack(), _axis("sleeves.0.params.fast", 8), _axis("overlays.0.params.target_vol", 0.2)
    )
    config = points[0].config
    assert config is not None and config.sleeves is not None
    assert config.sleeves[0].params == {"fast": 8, "slow": 20}
    assert config.overlays[0].params["target_vol"] == 0.2
    assert config.overlays[0].params["estimator"] == "garch"


def test_a_grid_above_the_limit_names_both_numbers() -> None:
    with pytest.raises(RunSetupError, match=r"6 points.*limit of 5") as error:
        _grid(
            single(),
            _axis("params.fast", 3, 4),
            _axis("params.slow", 20, 30, 40),
            max_points=5,
        )
    assert error.value.field == "axes"


def test_random_draws_distinct_points_reproducibly() -> None:
    axes = (_axis("params.fast", *range(2, 12)), _axis("params.slow", *range(20, 30)))

    def draw(seed: int) -> list[dict[str, Any]]:
        return [p.values for p in _grid(single(), *axes, method="random", max_points=7, seed=seed)]

    first = draw(1)
    assert first == draw(1) and first != draw(2)
    assert len({tuple(v.values()) for v in first}) == 7
    order = [tuple(v.values()) for v in first]
    assert order == sorted(order)
    assert len(_grid(single(), *axes, method="random", max_points=200)) == 100


def test_a_random_draw_does_not_build_a_huge_grid() -> None:
    values = list(range(2, 52))
    config = stack()
    axes = (
        _axis("sleeves.0.params.fast", *values),
        _axis("sleeves.0.params.slow", *[v + 60 for v in values]),
        _axis("sleeves.1.params.lookback", *[v + 30 for v in values]),
        _axis("overlays.0.params.vol_lookback", *[v + 30 for v in values]),
    )
    started = time.perf_counter()
    points = _grid(config, *axes, method="random", max_points=20)
    assert len(points) == 20 and time.perf_counter() - started < 5
