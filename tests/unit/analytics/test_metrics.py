"""Metrics against closed-form cases."""

from __future__ import annotations

import datetime as dt
import math

import numpy as np
import pytest

from shadowdesk.analytics.benchmark import benchmark_stats
from shadowdesk.analytics.drawdowns import (
    drawdown_periods,
    drawdown_series,
    max_drawdown,
    max_drawdown_duration,
    time_under_water,
    ulcer_index,
)
from shadowdesk.analytics.metrics import (
    METRIC_DEFINITIONS,
    DividendCash,
    Metrics,
    MetricsInput,
    SplitAdjustment,
    cagr,
    compute_metrics,
    daily_returns,
    moments,
    probabilistic_sharpe_ratio,
    round_trips,
    sharpe_ratio,
    sortino_ratio,
)
from shadowdesk.core.types import Fill, Side

DAYS = [dt.date(2024, 1, 1) + dt.timedelta(days=i) for i in range(10)]


def fill(day: int, side: Side, qty: float, price: float, commission: float = 0.0) -> Fill:
    return Fill(DAYS[day], "FAKEA", side, qty, price, price, commission, 0.0, "x", DAYS[day])


def test_cagr_and_returns() -> None:
    assert cagr(121.0, 100.0, 504) == pytest.approx(0.1)
    assert cagr(100.0, 100.0, 0) is None
    np.testing.assert_allclose(daily_returns(np.array([110.0, 99.0]), 100.0), [0.1, -0.1])


def test_sharpe_and_sortino_on_alternating_returns() -> None:
    a, b, n = 0.01, -0.005, 100
    r = np.array([a, b] * (n // 2))
    mean = (a + b) / 2
    std = abs(a - b) / 2 * math.sqrt(n / (n - 1))
    assert sharpe_ratio(r) == pytest.approx(mean / std * math.sqrt(252))
    downside = math.sqrt((b**2) / 2)
    assert sortino_ratio(r) == pytest.approx(mean / downside * math.sqrt(252))
    assert (
        sharpe_ratio(np.full(10, 0.001)) is None or abs(sharpe_ratio(np.full(10, 0.001)) or 0) > 1e6
    )
    assert sharpe_ratio(np.array([0.01])) is None
    assert sortino_ratio(np.array([0.01, 0.02])) is None  # no downside


def test_drawdowns() -> None:
    equity = np.array([100.0, 120.0, 90.0, 95.0, 130.0, 117.0])
    np.testing.assert_allclose(drawdown_series(equity), [0, 0, -0.25, -25 / 120, 0, -0.1])
    assert max_drawdown(equity) == pytest.approx(-0.25)
    assert max_drawdown_duration(equity) == 3  # peak 120 on day 1, regained on day 4
    assert time_under_water(equity) == 0.5
    expected_ulcer = math.sqrt((0.25**2 + (25 / 120) ** 2 + 0.1**2) / 6)
    assert ulcer_index(equity) == pytest.approx(expected_ulcer)
    periods = drawdown_periods(DAYS[:6], equity)
    assert [(p.peak, p.trough, p.recovered, p.sessions) for p in periods] == [
        (DAYS[1], DAYS[2], DAYS[4], 3),
        (DAYS[4], DAYS[5], None, 1),
    ]
    assert periods[0].depth == pytest.approx(-0.25)


def test_moments_and_psr() -> None:
    skew, kurt = moments(np.array([-1.0, 0.0, 1.0]))
    assert skew == pytest.approx(0.0) and kurt == pytest.approx(-1.5)
    rng = np.random.default_rng(5)
    r = rng.normal(0.001, 0.01, 2000)
    sr = r.mean() / r.std(ddof=1)
    s, k = moments(r)
    assert s is not None and k is not None
    expected = 0.5 * (
        1
        + math.erf(
            sr * math.sqrt(1999) / math.sqrt(1 - s * sr + (k + 2) / 4 * sr**2) / math.sqrt(2)
        )
    )
    assert probabilistic_sharpe_ratio(r) == pytest.approx(expected)
    assert probabilistic_sharpe_ratio(r) > 0.99
    assert probabilistic_sharpe_ratio(r - r.mean()) == pytest.approx(0.5, abs=1e-9)


def test_benchmark_regression_recovers_beta_and_alpha() -> None:
    rng = np.random.default_rng(1)
    b = rng.normal(0.0004, 0.01, 500)
    stats = benchmark_stats(2 * b + 0.0001, b)
    assert stats.beta == pytest.approx(2.0)
    assert stats.correlation == pytest.approx(1.0)
    assert stats.alpha == pytest.approx(0.0001 * 252)
    assert benchmark_stats(b[:2], b[:2]).beta is None
    with pytest.raises(ValueError, match="aligned"):
        benchmark_stats(b, b[:-1])


def test_round_trips_through_a_split_and_a_dividend() -> None:
    fills = [fill(0, Side.BUY, 10, 10.0, 1.0), fill(3, Side.SELL, 20, 6.0, 1.0)]
    trips, still_open = round_trips(
        fills,
        DAYS,
        splits=[SplitAdjustment(DAYS[1], "FAKEA", 2.0, 0.0)],
        dividends=[DividendCash(DAYS[2], "FAKEA", 5.0)],
    )
    assert still_open == 0
    (trip,) = trips
    assert trip.pnl == pytest.approx(-100 - 1 + 5 + 120 - 1)
    assert (trip.opened, trip.closed, trip.sessions) == (DAYS[0], DAYS[3], 3)


def test_round_trip_crossing_zero_reopens_the_remainder() -> None:
    fills = [fill(0, Side.BUY, 10, 10.0), fill(1, Side.SELL, 15, 12.0, 1.5)]
    trips, still_open = round_trips(fills, DAYS)
    assert [t.pnl for t in trips] == [pytest.approx(19.0)]  # 20 gain - 1.0 of the commission
    assert still_open == 1


def test_compute_metrics_end_to_end() -> None:
    equity = np.array([10_000.0, 10_100.0, 9_900.0, 10_200.0, 10_300.0])
    fills = [
        fill(0, Side.BUY, 10, 100.0, 1.0),
        fill(1, Side.SELL, 10, 110.0, 1.0),
        fill(2, Side.BUY, 10, 100.0, 1.0),
        fill(3, Side.SELL, 10, 95.0, 1.0),
    ]
    m = compute_metrics(
        MetricsInput(
            dates=DAYS[:5],
            equity=equity,
            initial_capital=10_000.0,
            fills=fills,
            gross_exposure=np.array([0.1, 0.0, 0.1, 0.0, 0.0]),
            net_exposure=np.array([0.1, 0.0, 0.1, 0.0, 0.0]),
            benchmark_equity=equity * 1.0,
        )
    )
    assert m.total_return == pytest.approx(0.03)
    assert m.cagr == pytest.approx(1.03 ** (252 / 5) - 1)
    assert m.round_trips == 2 and m.trades == 4 and m.open_positions == 0
    assert m.hit_rate == 0.5
    assert m.avg_win == pytest.approx(98.0) and m.avg_loss == pytest.approx(-52.0)
    assert m.profit_factor == pytest.approx(98 / 52)
    assert m.avg_holding_period == 1.0
    assert m.exposure_gross == pytest.approx(0.04)
    assert m.turnover == pytest.approx((4050 / 2) / equity.mean() * 252 / 5)
    assert m.cost_drag is not None and m.cost_drag > 0
    assert m.beta == pytest.approx(1.0) and m.correlation == pytest.approx(1.0)
    assert m.max_drawdown == pytest.approx(9_900 / 10_100 - 1)
    assert set(METRIC_DEFINITIONS) <= set(Metrics.model_fields)


def test_empty_run() -> None:
    m = compute_metrics(MetricsInput([], np.array([]), 1.0, [], np.array([]), np.array([])))
    assert m == Metrics()
