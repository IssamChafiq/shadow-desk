"""Read-side views of stored runs for the Run detail and Compare pages.

Nothing here re-runs anything: every series is derived from the files a run
stored, so what the UI shows is exactly what the run produced.
"""

from __future__ import annotations

import datetime as dt
import json
import math
from dataclasses import dataclass

import numpy as np
import polars as pl

from shadowdesk.analytics.drawdowns import drawdown_series
from shadowdesk.analytics.metrics import daily_returns
from shadowdesk.analytics.periodic import (
    ROLLING_WINDOW,
    PeriodReturn,
    cost_drag,
    monthly_returns,
    rolling_sharpe,
    rolling_volatility,
    yearly_returns,
)
from shadowdesk.runs.models import RunRecord

# Which value of each metric is best when runs are compared side by side.
# "neutral" metrics (exposure, beta, trade counts) describe a style, not a quality.
METRIC_DIRECTIONS: dict[str, str] = {
    "total_return": "higher",
    "cagr": "higher",
    "volatility": "lower",
    "sharpe": "higher",
    "sortino": "higher",
    "calmar": "higher",
    "psr": "higher",
    "max_drawdown": "higher",  # drawdowns are negative: closer to 0 is better
    "max_drawdown_duration": "lower",
    "time_under_water": "lower",
    "ulcer_index": "lower",
    "turnover": "lower",
    "cost_drag": "lower",
    "hit_rate": "higher",
    "profit_factor": "higher",
    "alpha": "higher",
    "information_ratio": "higher",
    "tracking_error": "neutral",
    "beta": "neutral",
    "correlation": "neutral",
    "exposure_gross": "neutral",
    "exposure_net": "neutral",
    "avg_holding_period": "neutral",
    "skewness": "higher",
    "kurtosis": "lower",
    "trades": "neutral",
}


@dataclass(frozen=True, slots=True)
class AnalyticsView:
    sessions: list[dt.date]
    monthly: list[PeriodReturn]
    yearly: list[PeriodReturn]
    rolling_sharpe: list[float | None]
    rolling_volatility: list[float | None]
    gross_exposure: list[float]
    net_exposure: list[float]
    cumulative_costs: list[float]
    cost_share_of_initial: list[float]
    cost_annual_bps: float | None


def analytics_view(record: RunRecord, equity: pl.DataFrame, fills: pl.DataFrame) -> AnalyticsView:
    """Monthly and yearly returns, rolling one-year risk and cost drag of a run."""
    sessions: list[dt.date] = equity["session"].to_list()
    values = equity["equity"].to_numpy().astype(np.float64)
    returns = daily_returns(values, record.initial_capital)
    costs = [
        (row["session"], float(row["commission"]) + float(row["slippage_cost"]))
        for row in fills.select("session", "commission", "slippage_cost").to_dicts()
    ]
    drag = cost_drag(sessions, values, record.initial_capital, costs)
    return AnalyticsView(
        sessions=sessions,
        monthly=monthly_returns(sessions, values, record.initial_capital),
        yearly=yearly_returns(sessions, values, record.initial_capital),
        rolling_sharpe=rolling_sharpe(
            returns, ROLLING_WINDOW, record.config.execution.daily_cash_rate()
        ),
        rolling_volatility=rolling_volatility(returns, ROLLING_WINDOW),
        gross_exposure=equity["gross_exposure"].to_list(),
        net_exposure=equity["net_exposure"].to_list(),
        cumulative_costs=drag.cumulative,
        cost_share_of_initial=drag.share_of_initial,
        cost_annual_bps=drag.annual_bps,
    )


@dataclass(frozen=True, slots=True)
class Indicator:
    name: str
    pane: str
    values: list[float | None]


def indicator_series(
    targets: pl.DataFrame, symbol: str, sessions: list[dt.date], closes: list[float | None]
) -> tuple[list[Indicator], list[float | None]]:
    """Signal values the strategy logged for ``symbol``, aligned on ``sessions``.

    The strategy records the indicator values behind each decision
    (``diagnostics``), computed on prices adjusted *as of that day* (no
    look-ahead). The chart's candles are adjusted as of the run's end,
    so after a later split or dividend the two scales differ by a constant
    factor per day: the candle close divided by the close the strategy saw.
    Price-scale indicators (moving averages, bands) are multiplied by that
    factor and drawn over the candles; others (RSI, z-scores) keep their values
    and get their own pane. The strategy's ``close`` itself is not repeated.
    """
    rows = targets.filter(pl.col("symbol") == symbol).select("as_of", "weight", "diagnostics")
    by_day: dict[dt.date, dict[str, float | None]] = {}
    weights_by_day: dict[dt.date, float] = {}
    names: list[str] = []
    for row in rows.to_dicts():
        diag: dict[str, float | None] = json.loads(row["diagnostics"] or "{}")
        by_day[row["as_of"]] = diag
        weights_by_day[row["as_of"]] = float(row["weight"])
        for key in diag:
            if key != "close" and key not in names:
                names.append(key)

    seen: list[float | None] = [by_day.get(day, {}).get("close") for day in sessions]
    reference = [s if s is not None else c for s, c in zip(seen, closes, strict=True)]
    factors: list[float | None] = [
        c / s if c is not None and s is not None and s > 0 else None
        for c, s in zip(closes, seen, strict=True)
    ]
    out: list[Indicator] = []
    for name in sorted(names):
        values = [by_day.get(day, {}).get(name) for day in sessions]
        ratios = [
            v / r
            for v, r in zip(values, reference, strict=True)
            if v is not None and r is not None and r > 0 and math.isfinite(v)
        ]
        on_price = bool(ratios) and 0.5 <= float(np.median(ratios)) <= 2.0
        if on_price:
            values = [
                v * f if v is not None and f is not None else v
                for v, f in zip(values, factors, strict=True)
            ]
        out.append(Indicator(name, "price" if on_price else "separate", values))
    return out, [weights_by_day.get(day) for day in sessions]


@dataclass(frozen=True, slots=True)
class CompareView:
    sessions: list[dt.date]
    equity: list[list[float]]
    drawdown: list[list[float]]
    correlation: list[list[float | None]]
    differences: list[str]


class NoOverlapError(ValueError):
    pass


def run_label(record: RunRecord) -> str:
    """Short name of a run in legends: strategy and the end of its id."""
    return f"{record.config.strategy} · {record.run_id[-6:]}"


def _differences(records: list[RunRecord]) -> list[str]:
    """Assumptions that are not the same in every run: comparisons across them need care."""
    checks: list[tuple[str, list[str]]] = [
        ("engine", [r.assumptions.engine for r in records]),
        ("price basis", [r.assumptions.price_basis.value for r in records]),
        ("fill timing", [r.assumptions.fill_timing_label for r in records]),
        ("commission", [r.assumptions.commission for r in records]),
        ("slippage", [r.assumptions.slippage for r in records]),
        ("period", [f"{r.first_session} → {r.last_session}" for r in records]),
        (
            "universe",
            [
                f"{r.universe.name} v{r.universe.version}" if r.universe else "custom symbols"
                for r in records
            ],
        ),
        ("benchmark", [r.benchmark.symbol if r.benchmark else "none" for r in records]),
        ("initial capital", [f"{r.initial_capital:,.0f}" for r in records]),
    ]
    return [
        f"{name} differs: " + " vs ".join(dict.fromkeys(values))
        for name, values in checks
        if len(set(values)) > 1
    ]


def _correlation(a: np.ndarray, b: np.ndarray) -> float | None:
    if len(a) < 2 or float(np.std(a)) == 0 or float(np.std(b)) == 0:
        return None
    return float(np.corrcoef(a, b)[0, 1])


def compare_view(records: list[RunRecord], equities: list[pl.DataFrame]) -> CompareView:
    """Align runs on the sessions they share and rebase each curve to 1 on the first one.

    Rebasing makes curves with different starting capital or start dates
    comparable: each line shows the growth of 1 unit invested on the first
    common session. Correlations use daily returns over the common sessions
    only, so every pair is measured over the same days.
    """
    common: set[dt.date] | None = None
    for eq in equities:
        days = set(eq["session"].to_list())
        common = days if common is None else common & days
    sessions = sorted(common or set())
    if len(sessions) < 2:
        raise NoOverlapError("the runs share fewer than two sessions: nothing to compare")
    aligned: list[np.ndarray] = []
    for eq in equities:
        frame = eq.filter(pl.col("session").is_in(sessions)).sort("session")
        values = frame["equity"].to_numpy().astype(np.float64)
        aligned.append(values / values[0])
    returns = [v[1:] / v[:-1] - 1.0 for v in aligned]
    n = len(records)
    corr: list[list[float | None]] = [[None] * n for _ in range(n)]
    for i in range(n):
        for j in range(n):
            corr[i][j] = 1.0 if i == j else _correlation(returns[i], returns[j])
    return CompareView(
        sessions=sessions,
        equity=[[float(x) for x in v] for v in aligned],
        drawdown=[[float(x) for x in drawdown_series(v)] for v in aligned],
        correlation=corr,
        differences=_differences(records),
    )
