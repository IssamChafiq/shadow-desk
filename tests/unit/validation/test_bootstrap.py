"""Stationary bootstrap intervals: reproducible, sensible and silent on poor input."""

from __future__ import annotations

import math

import numpy as np
import pytest

from shadowdesk.analytics.drawdowns import max_drawdown
from shadowdesk.analytics.metrics import FloatArray, cagr, sharpe_ratio
from shadowdesk.validation.bootstrap import bootstrap_intervals


def _returns(n: int = 500) -> FloatArray:
    return np.random.default_rng(11).normal(0.0005, 0.01, n)


def test_the_same_seed_gives_the_same_intervals() -> None:
    run = [
        bootstrap_intervals(_returns(), risk_free_daily=0.0, paths=200, seed=seed)
        for seed in (5, 5, 6)
    ]
    assert run[0] == run[1] != run[2]


def test_estimates_match_the_metrics_and_lie_inside_their_intervals() -> None:
    returns = _returns()
    result = bootstrap_intervals(returns, risk_free_daily=0.0001, paths=500, seed=1)
    assert result is not None and result.paths == 500 and result.block_length >= 1
    equity = np.cumprod(1.0 + returns)
    assert result.cagr.estimate == cagr(float(equity[-1]), 1.0, len(returns))
    assert result.sharpe.estimate == sharpe_ratio(returns, 0.0001)
    assert result.max_drawdown.estimate == max_drawdown(np.concatenate(([1.0], equity)))
    for interval in (result.cagr, result.sharpe, result.max_drawdown):
        assert interval.low is not None and interval.high is not None
        assert interval.estimate is not None
        assert interval.low <= interval.estimate <= interval.high
    assert result.max_drawdown.high is not None and result.max_drawdown.high <= 0


def test_drawdown_counts_from_the_start_capital() -> None:
    returns = np.r_[-0.5, np.tile([0.001, 0.002], 40)]
    result = bootstrap_intervals(returns, risk_free_daily=0.0, paths=100, seed=1)
    assert result is not None
    assert result.max_drawdown.estimate == pytest.approx(-0.5)


@pytest.mark.parametrize(
    "returns",
    [
        np.array([]),
        _returns(59),
        np.zeros(500),
        np.full(500, 0.001),
        0.001 + np.tile([0.0, 2e-19], 250),
        np.r_[_returns(100), np.nan],
        np.r_[_returns(100), np.inf],
    ],
)
def test_unusable_series_give_none(returns: FloatArray) -> None:
    assert bootstrap_intervals(returns, risk_free_daily=0.0, paths=100, seed=1) is None


@pytest.mark.parametrize(
    "returns",
    [
        np.r_[np.zeros(79), 0.01],  # many paths are flat: no Sharpe
        np.r_[np.full(79, 0.001), -1.0],  # many paths are wiped out
        np.tile([0.01, -0.01], 40),
    ],
)
def test_degenerate_paths_stay_finite(returns: FloatArray) -> None:
    result = bootstrap_intervals(returns, risk_free_daily=0.0, paths=300, seed=2)
    assert result is not None
    for interval in (result.cagr, result.sharpe, result.max_drawdown):
        for value in (interval.low, interval.high):
            assert value is not None and math.isfinite(value)
