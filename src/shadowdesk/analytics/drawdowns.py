"""Drawdowns: how far and how long an account falls below its previous peak.

Investors live through drawdowns, not through average returns. A strategy
with a fine Sharpe ratio but a three-year, 40 % drawdown is one most people
abandon at the bottom. These measures make that pain visible.
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

FloatArray = npt.NDArray[np.float64]


def drawdown_series(equity: FloatArray) -> FloatArray:
    """``equity / running peak - 1``: 0 at a new high, -0.2 when 20 % below the peak."""
    values = np.asarray(equity, dtype=np.float64)
    if len(values) == 0:
        return values
    peaks = np.maximum.accumulate(values)
    return values / peaks - 1.0


def max_drawdown(equity: FloatArray) -> float:
    """Deepest peak-to-trough fall, as a negative fraction (``-0.35`` = 35 % below the peak)."""
    dd = drawdown_series(equity)
    return float(dd.min()) if len(dd) else 0.0


def _underwater_runs(dd: FloatArray) -> list[tuple[int, int, bool]]:
    """``(start, end, recovered)`` index ranges where the drawdown is below zero."""
    runs: list[tuple[int, int, bool]] = []
    start: int | None = None
    for i, value in enumerate(dd):
        if value < 0 and start is None:
            start = i
        elif value >= 0 and start is not None:
            runs.append((start, i, True))
            start = None
    if start is not None:
        runs.append((start, len(dd) - 1, False))
    return runs


def max_drawdown_duration(equity: FloatArray) -> int:
    """Longest stretch, in sessions, from a peak until equity regains it (or the run ends)."""
    dd = drawdown_series(equity)
    longest = 0
    for start, end, _ in _underwater_runs(dd):
        longest = max(longest, end - start + 1)  # from the peak (start - 1) to ``end``
    return longest


def time_under_water(equity: FloatArray) -> float:
    """Fraction of sessions spent below a previous peak."""
    dd = drawdown_series(equity)
    return float(np.mean(dd < 0)) if len(dd) else 0.0


def ulcer_index(equity: FloatArray) -> float:
    """Root mean square of the drawdowns (Martin, 1987), as a fraction.

    Unlike the maximum drawdown it counts both depth and duration: a long,
    shallow slump and a brief, deep one both raise it.
    """
    dd = drawdown_series(equity)
    return float(math.sqrt(np.mean(dd**2))) if len(dd) else 0.0


@dataclass(frozen=True, slots=True)
class DrawdownPeriod:
    peak: dt.date
    """Last session at the previous high."""
    trough: dt.date
    recovered: dt.date | None
    """First session back at the high, or ``None`` if still under water at the end."""
    depth: float
    sessions: int
    """Sessions from the peak to recovery (or to the end of the run)."""


def drawdown_periods(
    dates: Sequence[dt.date], equity: FloatArray, top: int = 5
) -> list[DrawdownPeriod]:
    """The ``top`` deepest drawdowns, deepest first."""
    dd = drawdown_series(equity)
    periods: list[DrawdownPeriod] = []
    for start, end, recovered in _underwater_runs(dd):
        peak = max(start - 1, 0)
        trough = start + int(np.argmin(dd[start : end + 1]))
        periods.append(
            DrawdownPeriod(
                peak=dates[peak],
                trough=dates[trough],
                recovered=dates[end] if recovered else None,
                depth=float(dd[trough]),
                sessions=end - peak,
            )
        )
    periods.sort(key=lambda p: p.depth)
    return periods[:top]
