from __future__ import annotations

import datetime as dt
import math

import numpy as np
import pytest

from shadowdesk.analytics.metrics import daily_returns, sharpe_ratio
from shadowdesk.analytics.periodic import (
    cost_drag,
    monthly_returns,
    rolling_sharpe,
    rolling_volatility,
    yearly_returns,
)

D = dt.date


def test_monthly_returns_hand_computed() -> None:
    dates = [D(2024, 1, 30), D(2024, 1, 31), D(2024, 2, 1), D(2024, 2, 29), D(2024, 3, 1)]
    equity = np.array([101.0, 110.0, 99.0, 121.0, 108.9])
    out = monthly_returns(dates, equity, 100.0)
    assert [(p.year, p.month, p.sessions) for p in out] == [
        (2024, 1, 2),
        (2024, 2, 2),
        (2024, 3, 1),
    ]
    assert out[0].value == pytest.approx(0.10)  # 110 / 100 - 1
    assert out[1].value == pytest.approx(0.10)  # 121 / 110 - 1
    assert out[2].value == pytest.approx(-0.10)  # 108.9 / 121 - 1


def test_periods_compound_to_total_return() -> None:
    dates = [D(2023, 12, 29), D(2024, 1, 2), D(2024, 6, 3), D(2025, 1, 2)]
    equity = np.array([105.0, 104.0, 120.0, 90.0])
    total = 90.0 / 100.0 - 1
    for fn in (monthly_returns, yearly_returns):
        product = math.prod(1 + p.value for p in fn(dates, equity, 100.0))
        assert product - 1 == pytest.approx(total)
    years = yearly_returns(dates, equity, 100.0)
    assert [(p.year, p.month) for p in years] == [(2023, None), (2024, None), (2025, None)]
    assert years[1].value == pytest.approx(120 / 105 - 1)


def test_rolling_sharpe_warmup_and_full_window_matches_run_sharpe() -> None:
    rng = np.random.default_rng(7)
    r = rng.normal(0.0005, 0.01, 300)
    out = rolling_sharpe(r, window=252)
    assert all(v is None for v in out[:251])
    assert out[251] == pytest.approx(sharpe_ratio(r[:252]))
    assert out[-1] == pytest.approx(sharpe_ratio(r[-252:]))


def test_rolling_sharpe_is_causal() -> None:
    rng = np.random.default_rng(3)
    r = rng.normal(0, 0.01, 40)
    full = rolling_sharpe(r, window=10)
    truncated = rolling_sharpe(r[:25], window=10)
    assert full[:25] == truncated


def test_rolling_sharpe_flat_window_is_none() -> None:
    assert rolling_sharpe(np.zeros(5), window=3) == [None] * 5


def test_rolling_volatility_hand_computed() -> None:
    r = np.array([0.01, -0.01, 0.01])
    out = rolling_volatility(r, window=2)
    # sample std of (0.01, -0.01) = sqrt(0.0002) ; x sqrt(252)
    expected = math.sqrt(0.0002) * math.sqrt(252)
    assert out == [None, pytest.approx(expected), pytest.approx(expected)]


def test_window_too_small() -> None:
    with pytest.raises(ValueError):
        rolling_volatility(np.zeros(3), window=1)


def test_cost_drag() -> None:
    dates = [D(2024, 1, 2), D(2024, 1, 3), D(2024, 1, 4)]
    equity = np.array([1000.0, 1000.0, 1000.0])
    out = cost_drag(dates, equity, 1000.0, [(D(2024, 1, 2), 1.0), (D(2024, 1, 4), 2.0)])
    assert out.cumulative == [1.0, 1.0, 3.0]
    assert out.share_of_initial == pytest.approx([0.001, 0.001, 0.003])
    # 3 paid over 3/252 of a year on mean equity 1000 -> 3/1000 * 84 = 25.2 % = 2520 bps
    assert out.annual_bps == pytest.approx(2520.0)


def test_daily_returns_feed() -> None:
    assert daily_returns(np.array([110.0, 99.0]), 100.0) == pytest.approx([0.1, -0.1])
