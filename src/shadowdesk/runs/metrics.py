"""The yardstick of a run: from the engine's books to its metrics.

Stored runs, their benchmark and the configurations of a study are all measured
here, so their numbers can be compared. This module stays light on purpose: the
processes that evaluate studies import it, so it must not import the run service
or the data service.
"""

from __future__ import annotations

import numpy as np

from shadowdesk.analytics.metrics import (
    DividendCash,
    Metrics,
    MetricsInput,
    SplitAdjustment,
    compute_metrics,
)
from shadowdesk.core.config import RunConfig
from shadowdesk.data.schema import ActionType
from shadowdesk.engines.base import RunResult


def run_metrics(
    result: RunResult, config: RunConfig, benchmark_curve: list[float | None] | None
) -> Metrics:
    """Returns, risk and trading statistics of one simulated account.

    The equity curve and the fills come from the engine; the start capital and
    the cash rate (the risk-free rate of the Sharpe ratio) from the config.
    Split and dividend cash are passed on so that trade results count what the
    holder actually received. Without a benchmark curve there is no alpha or beta.
    """
    bench = None
    if benchmark_curve is not None and any(v is not None for v in benchmark_curve):
        bench = np.array([np.nan if v is None else v for v in benchmark_curve])
    return compute_metrics(
        MetricsInput(
            dates=result.sessions,
            equity=np.array([p.equity_cents / 100 for p in result.equity]),
            initial_capital=config.initial_capital,
            fills=result.fills,
            gross_exposure=np.array([p.gross_exposure for p in result.equity]),
            net_exposure=np.array([p.net_exposure for p in result.equity]),
            risk_free_daily=config.execution.daily_cash_rate(),
            benchmark_equity=bench,
            splits=[
                SplitAdjustment(a.session, a.symbol, a.value, a.cash_cents / 100)
                for a in result.actions
                if a.kind == ActionType.SPLIT.value
            ],
            dividends=[
                DividendCash(a.session, a.symbol, a.cash_cents / 100)
                for a in result.actions
                if a.kind == ActionType.DIVIDEND.value
            ],
        )
    )
