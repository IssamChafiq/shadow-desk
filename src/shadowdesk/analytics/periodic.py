"""Calendar-period returns, rolling risk and cost drag for the Run detail page.

These series answer questions the single-number metrics cannot:

* **Monthly and yearly returns** show *when* a strategy earned its money. A
  CAGR of 8 % made of one +60 % year and many flat ones is a different bet from
  a steady 8 % a year.
* **Rolling Sharpe and volatility** show whether the risk-adjusted edge is
  stable or concentrated in one regime. A one-year Sharpe that swings from +3
  to -2 says the full-period Sharpe is an average of very different worlds.
* **Cost drag** shows how much of the gross performance the frictions
  (commissions and slippage) ate. A strategy that trades a lot can look good
  frictionless and lose its edge entirely once costs are counted.

Everything here is causal: the value at session *t* only uses data up to *t*.
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from shadowdesk.analytics.metrics import SESSIONS_PER_YEAR, FloatArray

ROLLING_WINDOW = SESSIONS_PER_YEAR
"""One trading year: the usual horizon for a rolling Sharpe."""


@dataclass(frozen=True, slots=True)
class PeriodReturn:
    """Compounded return of one calendar month (``month`` 1-12) or year (``month`` None)."""

    year: int
    month: int | None
    value: float
    sessions: int
    """Sessions of the run inside the period; fewer than usual on the run's first and last."""


def _period_returns(
    dates: Sequence[dt.date], equity: FloatArray, initial: float, *, monthly: bool
) -> list[PeriodReturn]:
    """Return of each period: closing equity of the period / closing equity of the previous one.

    The first period is measured against the initial capital, so the periods
    compound exactly to the total return of the run.
    """
    out: list[PeriodReturn] = []
    base = initial
    i = 0
    n = len(dates)
    while i < n:
        key = (dates[i].year, dates[i].month if monthly else None)
        j = i
        while j + 1 < n and (dates[j + 1].year, dates[j + 1].month if monthly else None) == key:
            j += 1
        close = float(equity[j])
        out.append(PeriodReturn(key[0], key[1], close / base - 1.0, j - i + 1))
        base = close
        i = j + 1
    return out


def monthly_returns(
    dates: Sequence[dt.date], equity: FloatArray, initial: float
) -> list[PeriodReturn]:
    """Compounded return of every calendar month the run covers."""
    return _period_returns(dates, equity, initial, monthly=True)


def yearly_returns(
    dates: Sequence[dt.date], equity: FloatArray, initial: float
) -> list[PeriodReturn]:
    """Compounded return of every calendar year the run covers."""
    return _period_returns(dates, equity, initial, monthly=False)


def rolling_sharpe(
    returns: FloatArray, window: int = ROLLING_WINDOW, risk_free_daily: float = 0.0
) -> list[float | None]:
    """Annualised Sharpe ratio over the trailing ``window`` daily returns, at each session.

    ``None`` until a full window exists, and when the window has no volatility
    (e.g. a year entirely in cash). Same definition as the run's Sharpe
    (sample standard deviation, x sqrt(252)), so a window covering the whole run
    gives the run's Sharpe.
    """
    r = np.asarray(returns, dtype=np.float64) - risk_free_daily
    out: list[float | None] = [None] * len(r)
    if window < 2:
        raise ValueError("window must be at least 2")
    for end in range(window, len(r) + 1):
        w = r[end - window : end]
        std = float(np.std(w, ddof=1))
        if std > 0 and math.isfinite(std):
            out[end - 1] = float(np.mean(w)) / std * math.sqrt(SESSIONS_PER_YEAR)
    return out


def rolling_volatility(returns: FloatArray, window: int = ROLLING_WINDOW) -> list[float | None]:
    """Annualised volatility (sample std x sqrt(252)) over the trailing ``window`` returns.

    How much the account's value moved over the last year: 0.15 means a
    typical yearly swing of about 15 % of equity.
    """
    r = np.asarray(returns, dtype=np.float64)
    out: list[float | None] = [None] * len(r)
    if window < 2:
        raise ValueError("window must be at least 2")
    for end in range(window, len(r) + 1):
        out[end - 1] = float(np.std(r[end - window : end], ddof=1)) * math.sqrt(SESSIONS_PER_YEAR)
    return out


@dataclass(frozen=True, slots=True)
class CostDrag:
    """Frictions paid over the run.

    ``cumulative`` is the money paid in commissions and slippage up to each
    session; ``share_of_initial`` divides it by the initial capital, so 0.03
    means frictions have consumed 3 % of the starting money so far.
    ``annual_bps`` is total frictions per year as basis points of mean equity:
    the yearly "fee" the strategy's own trading charges itself.
    """

    cumulative: list[float]
    share_of_initial: list[float]
    annual_bps: float | None


def cost_drag(
    dates: Sequence[dt.date],
    equity: FloatArray,
    initial: float,
    costs: Sequence[tuple[dt.date, float]],
) -> CostDrag:
    """Cumulative frictions per session from ``(session, commission + slippage)`` pairs."""
    per_day: dict[dt.date, float] = {}
    for day, amount in costs:
        per_day[day] = per_day.get(day, 0.0) + amount
    cumulative: list[float] = []
    total = 0.0
    for day in dates:
        total += per_day.get(day, 0.0)
        cumulative.append(total)
    share = [c / initial for c in cumulative]
    annual: float | None = None
    eq = np.asarray(equity, dtype=np.float64)
    if len(dates) > 0 and float(eq.mean()) > 0:
        years = len(dates) / SESSIONS_PER_YEAR
        annual = total / float(eq.mean()) / years * 10_000
    return CostDrag(cumulative, share, annual)
