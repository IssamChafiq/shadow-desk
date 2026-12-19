"""Performance metrics computed from an engine's equity curve and fills.

All annualisation uses 252 sessions per year. Returns are simple daily returns
of account equity, after every cost. Metrics that cannot be computed (too few
sessions, zero volatility, no closed trades) are ``None``, never a made-up 0.

The Deflated Sharpe Ratio needs the variance of Sharpe ratios across a
family's trials and arrives with the trial registry. The Probabilistic
Sharpe Ratio is computed here.
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np
import numpy.typing as npt
from pydantic import BaseModel

from shadowdesk.analytics.benchmark import benchmark_stats
from shadowdesk.analytics.drawdowns import (
    max_drawdown,
    max_drawdown_duration,
    time_under_water,
    ulcer_index,
)
from shadowdesk.core.types import Fill

FloatArray = npt.NDArray[np.float64]
SESSIONS_PER_YEAR = 252


class Metrics(BaseModel):
    """Every metric of one run. Fractions, not percentages (0.12 = 12 %)."""

    total_return: float | None = None
    cagr: float | None = None
    volatility: float | None = None
    sharpe: float | None = None
    sortino: float | None = None
    calmar: float | None = None
    max_drawdown: float | None = None
    max_drawdown_duration: int | None = None
    time_under_water: float | None = None
    ulcer_index: float | None = None
    turnover: float | None = None
    avg_holding_period: float | None = None
    exposure_gross: float | None = None
    exposure_net: float | None = None
    hit_rate: float | None = None
    profit_factor: float | None = None
    avg_win: float | None = None
    avg_loss: float | None = None
    skewness: float | None = None
    kurtosis: float | None = None
    beta: float | None = None
    correlation: float | None = None
    alpha: float | None = None
    tracking_error: float | None = None
    information_ratio: float | None = None
    cost_drag: float | None = None
    psr: float | None = None
    trades: int = 0
    round_trips: int = 0
    open_positions: int = 0
    sessions: int = 0


# Plain-language definitions served with the metrics (tooltips in the UI).
METRIC_DEFINITIONS: dict[str, str] = {
    "total_return": "Final equity / initial capital - 1.",
    "cagr": "Compound annual growth rate: (final / initial)^(252 / sessions) - 1.",
    "volatility": "Standard deviation of daily returns x sqrt(252).",
    "sharpe": "Mean daily excess return / its standard deviation x sqrt(252). "
    "Excess over the cash rate of the run (0 when cash interest is off).",
    "sortino": "Like Sharpe, but only days below the risk-free rate count as risk "
    "(downside deviation).",
    "calmar": "CAGR / |maximum drawdown|: return earned per unit of worst pain.",
    "max_drawdown": "Deepest fall from a previous equity peak.",
    "max_drawdown_duration": "Longest number of sessions from a peak until it was regained.",
    "time_under_water": "Share of sessions spent below a previous peak.",
    "ulcer_index": "Root mean square of drawdowns: counts both depth and duration.",
    "turnover": "Traded value per year as a multiple of equity: (sum of |trades| / 2) / "
    "mean equity, annualised. 1.0 means the portfolio is replaced once a year.",
    "avg_holding_period": "Mean sessions from opening a position to closing it.",
    "exposure_gross": "Mean of sum(|position values|) / equity.",
    "exposure_net": "Mean of sum(position values) / equity (longs minus shorts).",
    "hit_rate": "Share of closed round trips with a positive P&L.",
    "profit_factor": "Sum of winning round-trip P&L / |sum of losing round-trip P&L|.",
    "avg_win": "Mean P&L of winning round trips, in currency.",
    "avg_loss": "Mean P&L of losing round trips, in currency (negative).",
    "skewness": "Asymmetry of daily returns; negative means rare large losses.",
    "kurtosis": "Excess kurtosis of daily returns; above 0 means fatter tails than normal.",
    "beta": "Slope of the regression of excess returns on the benchmark's.",
    "correlation": "Correlation of daily returns with the benchmark.",
    "alpha": "Annualised intercept of that regression: return not explained by beta.",
    "tracking_error": "Annualised volatility of the daily return difference with the benchmark.",
    "information_ratio": "Annualised mean return difference / tracking error.",
    "cost_drag": "CAGR lost to commissions and slippage: CAGR before costs - CAGR after.",
    "psr": "Probabilistic Sharpe Ratio (Bailey & Lopez de Prado 2012): probability that "
    "the true Sharpe is above 0, given the sample length, skewness and kurtosis.",
}


@dataclass(frozen=True, slots=True)
class RoundTrip:
    """A position from flat to flat in one symbol, with its net P&L."""

    symbol: str
    opened: dt.date
    closed: dt.date
    sessions: int
    pnl: float
    """Net of commissions; includes dividends received or paid while open (raw basis)."""


@dataclass(frozen=True, slots=True)
class SplitAdjustment:
    session: dt.date
    symbol: str
    ratio: float
    cash: float
    """Cash in lieu paid for a fractional share (0 when none)."""


@dataclass(frozen=True, slots=True)
class DividendCash:
    session: dt.date
    symbol: str
    cash: float


@dataclass
class _Open:
    opened: dt.date
    quantity: float = 0.0
    pnl: float = 0.0


@dataclass(frozen=True, slots=True)
class MetricsInput:
    dates: Sequence[dt.date]
    equity: FloatArray
    """Equity in currency at each close; ``equity[0]`` is after the first session."""
    initial_capital: float
    fills: Sequence[Fill]
    gross_exposure: FloatArray
    net_exposure: FloatArray
    risk_free_daily: float = 0.0
    benchmark_equity: FloatArray | None = None
    """Benchmark equity aligned on ``dates`` (NaN where missing)."""
    splits: Sequence[SplitAdjustment] = field(default_factory=tuple)
    dividends: Sequence[DividendCash] = field(default_factory=tuple)


def daily_returns(equity: FloatArray, initial: float) -> FloatArray:
    """Simple returns of each session, the first one measured against ``initial``."""
    values = np.concatenate(([initial], np.asarray(equity, dtype=np.float64)))
    return values[1:] / values[:-1] - 1.0


def cagr(final: float, initial: float, sessions: int) -> float | None:
    if sessions <= 0 or initial <= 0 or final <= 0:
        return None
    return float((final / initial) ** (SESSIONS_PER_YEAR / sessions) - 1.0)


def sharpe_ratio(returns: FloatArray, risk_free_daily: float = 0.0) -> float | None:
    """Annualised Sharpe ratio of daily returns."""
    excess = np.asarray(returns, dtype=np.float64) - risk_free_daily
    if len(excess) < 2:
        return None
    std = float(np.std(excess, ddof=1))
    if std == 0 or not math.isfinite(std):
        return None
    return float(np.mean(excess)) / std * math.sqrt(SESSIONS_PER_YEAR)


def sortino_ratio(returns: FloatArray, risk_free_daily: float = 0.0) -> float | None:
    excess = np.asarray(returns, dtype=np.float64) - risk_free_daily
    if len(excess) < 2:
        return None
    downside = math.sqrt(float(np.mean(np.minimum(excess, 0.0) ** 2)))
    if downside == 0:
        return None
    return float(np.mean(excess)) / downside * math.sqrt(SESSIONS_PER_YEAR)


def moments(returns: FloatArray) -> tuple[float | None, float | None]:
    """Sample skewness and excess kurtosis (population moments, as in Bailey & Lopez de Prado)."""
    r = np.asarray(returns, dtype=np.float64)
    if len(r) < 3:
        return None, None
    centred = r - r.mean()
    m2 = float(np.mean(centred**2))
    if m2 == 0:
        return None, None
    skew = float(np.mean(centred**3)) / m2**1.5
    kurt = float(np.mean(centred**4)) / m2**2 - 3.0
    return skew, kurt


def _normal_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def probabilistic_sharpe_ratio(
    returns: FloatArray, risk_free_daily: float = 0.0, benchmark_sharpe: float = 0.0
) -> float | None:
    """PSR: the probability that the true (daily) Sharpe exceeds ``benchmark_sharpe``.

    ``PSR = Phi((SR - SR*) sqrt(n - 1) / sqrt(1 - g3 SR + (g4 - 1) / 4 SR^2))``,
    with the non-annualised Sharpe ``SR``, skewness ``g3`` and (non-excess)
    kurtosis ``g4`` (Bailey & Lopez de Prado, 2012). A short, skewed, fat-tailed
    record earns less confidence than a long, well-behaved one with the same Sharpe.
    """
    excess = np.asarray(returns, dtype=np.float64) - risk_free_daily
    n = len(excess)
    if n < 3:
        return None
    std = float(np.std(excess, ddof=1))
    if std == 0:
        return None
    sr = float(np.mean(excess)) / std
    skew, kurt = moments(excess)
    if skew is None or kurt is None:
        return None
    denominator = 1.0 - skew * sr + (kurt + 3.0 - 1.0) / 4.0 * sr**2
    if denominator <= 0:
        return None
    return _normal_cdf((sr - benchmark_sharpe) * math.sqrt(n - 1) / math.sqrt(denominator))


def round_trips(
    fills: Sequence[Fill],
    dates: Sequence[dt.date],
    splits: Sequence[SplitAdjustment] = (),
    dividends: Sequence[DividendCash] = (),
) -> tuple[list[RoundTrip], int]:
    """Group fills into flat-to-flat round trips; returns them and the count still open.

    P&L is the net cash flow of the round trip: sale proceeds minus purchase
    costs minus commissions, plus dividends received while it was open (slippage
    is already in the fill prices). Splits rescale the open quantity so a
    position bought before a split closes cleanly after it.
    """
    index = {d: i for i, d in enumerate(dates)}
    events: list[tuple[dt.date, int, object]] = []
    for split in splits:
        events.append((split.session, 0, split))
    for dividend in dividends:
        events.append((dividend.session, 1, dividend))
    for fill in fills:
        events.append((fill.session, 2, fill))
    events.sort(key=lambda e: (e[0], e[1]))

    open_trips: dict[str, _Open] = {}
    closed: list[RoundTrip] = []

    def close(symbol: str, trip: _Open, day: dt.date) -> None:
        sessions = index.get(day, 0) - index.get(trip.opened, 0)
        closed.append(RoundTrip(symbol, trip.opened, day, sessions, trip.pnl))

    for day, _, event in events:
        if isinstance(event, SplitAdjustment):
            trip = open_trips.get(event.symbol)
            if trip is not None:
                trip.quantity *= event.ratio
                if event.cash:
                    trip.quantity = float(math.trunc(round(trip.quantity, 9)))
                    trip.pnl += event.cash
                if trip.quantity == 0:
                    close(event.symbol, trip, day)
                    del open_trips[event.symbol]
        elif isinstance(event, DividendCash):
            trip = open_trips.get(event.symbol)
            if trip is not None:
                trip.pnl += event.cash
        elif isinstance(event, Fill):
            signed = event.signed_quantity
            trip = open_trips.get(event.symbol)
            if trip is None:
                trip = open_trips[event.symbol] = _Open(day)
            before = trip.quantity
            after = round(before + signed, 9)
            if before != 0 and after != 0 and (before > 0) != (after > 0):
                # Crossing zero: close at the crossing, reopen the remainder.
                closing_share = abs(before) / abs(signed)
                trip.pnl += before * event.fill_price - event.commission * closing_share
                close(event.symbol, trip, day)
                open_trips[event.symbol] = _Open(
                    day,
                    after,
                    -after * event.fill_price - event.commission * (1 - closing_share),
                )
                continue
            trip.pnl += -signed * event.fill_price - event.commission
            trip.quantity = after
            if after == 0:
                close(event.symbol, trip, day)
                del open_trips[event.symbol]
    return closed, len(open_trips)


def compute_metrics(data: MetricsInput) -> Metrics:
    equity = np.asarray(data.equity, dtype=np.float64)
    n = len(equity)
    if n == 0:
        return Metrics()
    returns = daily_returns(equity, data.initial_capital)
    # The first session starts flat at the initial capital; its return is noise-free 0
    # unless costs hit on day one. Annualisation counts every session of the run.
    final = float(equity[-1])
    rf = data.risk_free_daily

    trips, still_open = round_trips(data.fills, data.dates, data.splits, data.dividends)
    wins = [t.pnl for t in trips if t.pnl > 0]
    losses = [t.pnl for t in trips if t.pnl < 0]
    notional = sum(abs(f.notional) for f in data.fills)
    mean_equity = float(np.mean(equity))

    costs = np.zeros(n)
    position = {d: i for i, d in enumerate(data.dates)}
    for fill in data.fills:
        at = position.get(fill.session)
        if at is not None:
            costs[at] += fill.commission + fill.slippage_cost
    gross_final = final + float(costs.sum())
    net_cagr = cagr(final, data.initial_capital, n)
    gross_cagr = cagr(gross_final, data.initial_capital, n)

    skew, kurt = moments(returns)
    dd = max_drawdown(np.concatenate(([data.initial_capital], equity)))
    run_cagr = net_cagr
    metrics = Metrics(
        total_return=final / data.initial_capital - 1.0,
        cagr=run_cagr,
        volatility=float(np.std(returns, ddof=1)) * math.sqrt(SESSIONS_PER_YEAR) if n > 1 else None,
        sharpe=sharpe_ratio(returns, rf),
        sortino=sortino_ratio(returns, rf),
        calmar=(run_cagr / abs(dd)) if run_cagr is not None and dd < 0 else None,
        max_drawdown=dd,
        max_drawdown_duration=max_drawdown_duration(
            np.concatenate(([data.initial_capital], equity))
        ),
        time_under_water=time_under_water(equity),
        ulcer_index=ulcer_index(np.concatenate(([data.initial_capital], equity))),
        turnover=(notional / 2 / mean_equity) * SESSIONS_PER_YEAR / n if mean_equity > 0 else None,
        avg_holding_period=float(np.mean([t.sessions for t in trips])) if trips else None,
        exposure_gross=float(np.mean(data.gross_exposure)) if len(data.gross_exposure) else None,
        exposure_net=float(np.mean(data.net_exposure)) if len(data.net_exposure) else None,
        hit_rate=len(wins) / len(trips) if trips else None,
        profit_factor=(sum(wins) / -sum(losses)) if losses else None,
        avg_win=float(np.mean(wins)) if wins else None,
        avg_loss=float(np.mean(losses)) if losses else None,
        skewness=skew,
        kurtosis=kurt,
        cost_drag=(gross_cagr - net_cagr)
        if gross_cagr is not None and net_cagr is not None
        else None,
        psr=probabilistic_sharpe_ratio(returns, rf),
        trades=len(data.fills),
        round_trips=len(trips),
        open_positions=still_open,
        sessions=n,
    )
    if data.benchmark_equity is not None:
        bench = np.asarray(data.benchmark_equity, dtype=np.float64)
        bench_returns = np.full(n, np.nan)
        bench_returns[1:] = bench[1:] / bench[:-1] - 1.0
        stats = benchmark_stats(returns, bench_returns, rf)
        metrics = metrics.model_copy(
            update={
                "beta": stats.beta,
                "correlation": stats.correlation,
                "alpha": stats.alpha,
                "tracking_error": stats.tracking_error,
                "information_ratio": stats.information_ratio,
            }
        )
    return metrics
