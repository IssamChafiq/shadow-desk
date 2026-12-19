"""Causal indicators: the value at index ``t`` uses inputs at ``t`` and before only.

Every function takes a 1-D array ordered oldest first and returns an array of
the same length, NaN where the window is not yet full or contains a NaN. No
function here may look at later elements: the look-ahead suite checks this by
truncation (``f(x[:t+1])[t] == f(x)[t]``).
"""

from __future__ import annotations

import numpy as np
import numpy.typing as npt

FloatArray = npt.NDArray[np.float64]


def _check_window(window: int) -> None:
    if window < 1:
        raise ValueError("window must be at least 1")


def sma(values: FloatArray, window: int) -> FloatArray:
    """Simple moving average: the mean of the last ``window`` values.

    The workhorse of trend following: it smooths daily noise so the direction
    of the price is easier to see. Computed directly (not by cumulative sums)
    for the value used in decisions, so it equals ``mean(x[t-window+1:t+1])``.
    """
    _check_window(window)
    x = np.asarray(values, dtype=np.float64)
    n = len(x)
    out = np.full(n, np.nan)
    if window > n:
        return out
    windows = np.lib.stride_tricks.sliding_window_view(x, window)
    out[window - 1 :] = windows.mean(axis=1)
    return out


def last_sma(values: FloatArray, window: int) -> float:
    """``sma(values, window)[-1]`` without computing the whole series."""
    _check_window(window)
    if len(values) < window:
        return float("nan")
    return float(np.mean(values[-window:]))


def ema(values: FloatArray, span: int) -> FloatArray:
    """Exponential moving average with ``alpha = 2 / (span + 1)``, seeded by the first SMA.

    Recent prices weigh more than old ones, so it reacts faster than an SMA of the
    same length. A NaN input restarts the seed, so a gap never leaks stale values.
    """
    _check_window(span)
    x = np.asarray(values, dtype=np.float64)
    out = np.full(len(x), np.nan)
    alpha = 2.0 / (span + 1.0)
    prev = np.nan
    run = 0
    for i, value in enumerate(x):
        if np.isnan(value):
            prev, run = np.nan, 0
            continue
        run += 1
        if run < span:
            continue
        if run == span:
            prev = float(np.mean(x[i - span + 1 : i + 1]))
        else:
            prev = alpha * value + (1 - alpha) * prev
        out[i] = prev
    return out


def rolling_std(values: FloatArray, window: int, ddof: int = 1) -> FloatArray:
    """Rolling standard deviation over ``window`` values (sample, ``ddof=1``, by default)."""
    _check_window(window)
    if window - ddof < 1:
        raise ValueError("window must exceed ddof")
    x = np.asarray(values, dtype=np.float64)
    n = len(x)
    out = np.full(n, np.nan)
    if window > n:
        return out
    windows = np.lib.stride_tricks.sliding_window_view(x, window)
    out[window - 1 :] = windows.std(axis=1, ddof=ddof)
    return out


def simple_returns(values: FloatArray) -> FloatArray:
    """``x[t] / x[t-1] - 1``; the first element is NaN."""
    x = np.asarray(values, dtype=np.float64)
    out = np.full(len(x), np.nan)
    if len(x) > 1:
        out[1:] = x[1:] / x[:-1] - 1.0
    return out
