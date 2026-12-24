"""The Deflated Sharpe Ratio against published numbers and the stored metrics."""

from __future__ import annotations

import datetime as dt
import math

import numpy as np
import pytest

from shadowdesk.analytics.metrics import (
    SESSIONS_PER_YEAR,
    MetricsInput,
    compute_metrics,
    probabilistic_sharpe_ratio,
)
from shadowdesk.validation.statistics import deflated_sharpe, expected_max_sharpe


def test_the_papers_example() -> None:
    """Bailey & Lopez de Prado (2014): SR 2.5 and V 0.5 annualised, over 250 days a year.

    The published per-day numbers come from the paper's 250 days, so the inputs are
    de-annualised with 250 here; ``deflated_sharpe`` takes a 252-day annualised
    Sharpe, so the daily one is annualised again with our constant.
    """
    paper_days = 250
    benchmark = expected_max_sharpe(100, 0.5 / paper_days)
    assert benchmark == pytest.approx(0.113172, abs=1e-6)
    dsr = deflated_sharpe(
        sharpe=2.5 / math.sqrt(paper_days) * math.sqrt(SESSIONS_PER_YEAR),
        sessions=1250,
        skewness=-3.0,
        excess_kurtosis=10.0 - 3.0,
        benchmark_daily=benchmark,
    )
    assert dsr == pytest.approx(0.900397, abs=1e-6)


@pytest.mark.parametrize(("trials", "variance"), [(0, 0.1), (1, 0.1), (50, None), (50, 0.0)])
def test_no_luck_without_selection_or_dispersion(trials: int, variance: float | None) -> None:
    assert expected_max_sharpe(trials, variance) == 0.0


@pytest.mark.parametrize("risk_free", [0.0, 0.0002])
def test_against_zero_it_is_the_stored_psr(risk_free: float) -> None:
    returns = np.random.default_rng(3).normal(0.0006, 0.01, 300)
    equity = 1000.0 * np.cumprod(1.0 + returns)
    first = dt.date(2024, 1, 1)
    metrics = compute_metrics(
        MetricsInput(
            dates=[first + dt.timedelta(days=i) for i in range(len(equity))],
            equity=equity,
            initial_capital=1000.0,
            fills=[],
            gross_exposure=np.ones(len(equity)),
            net_exposure=np.ones(len(equity)),
            risk_free_daily=risk_free,
        )
    )
    dsr = deflated_sharpe(
        sharpe=metrics.sharpe,
        sessions=metrics.sessions,
        skewness=metrics.skewness,
        excess_kurtosis=metrics.kurtosis,
        benchmark_daily=0.0,
    )
    assert metrics.psr is not None
    assert dsr == pytest.approx(metrics.psr, abs=1e-9)


def test_more_trials_never_raise_the_dsr() -> None:
    values = [
        deflated_sharpe(
            sharpe=1.5,
            sessions=750,
            skewness=-0.5,
            excess_kurtosis=2.0,
            benchmark_daily=expected_max_sharpe(n, 0.001),
        )
        for n in (1, 2, 3, 5, 10, 100, 1000, 100_000)
    ]
    dsr = [v for v in values if v is not None]
    assert len(dsr) == len(values) and dsr == sorted(dsr, reverse=True) and dsr[-1] < dsr[0]


@pytest.mark.parametrize(
    ("sharpe", "sessions", "skewness", "kurtosis"),
    [
        (None, 250, 0.0, 0.0),
        (1.0, 2, 0.0, 0.0),
        (1.0, 250, None, 0.0),
        (1.0, 250, 0.0, None),
        (math.sqrt(SESSIONS_PER_YEAR), 250, 3.0, 0.0),  # non-positive denominator
    ],
)
def test_none_when_it_cannot_be_computed(
    sharpe: float | None, sessions: int, skewness: float | None, kurtosis: float | None
) -> None:
    assert (
        deflated_sharpe(
            sharpe=sharpe,
            sessions=sessions,
            skewness=skewness,
            excess_kurtosis=kurtosis,
            benchmark_daily=0.0,
        )
        is None
    )


def test_psr_has_the_same_none_rule_for_short_series() -> None:
    assert probabilistic_sharpe_ratio(np.array([0.01, 0.02])) is None
