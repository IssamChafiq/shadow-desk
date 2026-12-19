"""Comparison with a benchmark: beta, correlation and alpha.

A strategy that simply holds more stocks than its benchmark earns more in
bull markets without any skill. Regressing its excess returns on the
benchmark's separates that market exposure (beta) from what is left (alpha).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

FloatArray = npt.NDArray[np.float64]
SESSIONS_PER_YEAR = 252


@dataclass(frozen=True, slots=True)
class BenchmarkStats:
    beta: float | None
    """Sensitivity to the benchmark: 1.2 means +1.2 % on a +1 % benchmark day, on average."""
    correlation: float | None
    alpha: float | None
    """Annualised intercept of the regression of excess returns (return not explained by beta)."""
    tracking_error: float | None
    """Annualised volatility of the return difference with the benchmark."""
    information_ratio: float | None
    """Annualised mean return difference divided by tracking error."""


EMPTY = BenchmarkStats(None, None, None, None, None)


def benchmark_stats(
    returns: FloatArray, benchmark_returns: FloatArray, risk_free_daily: float = 0.0
) -> BenchmarkStats:
    """OLS of ``r - rf`` on ``rb - rf`` over sessions where both returns exist."""
    r = np.asarray(returns, dtype=np.float64)
    b = np.asarray(benchmark_returns, dtype=np.float64)
    if r.shape != b.shape:
        raise ValueError("returns and benchmark returns must be aligned")
    ok = np.isfinite(r) & np.isfinite(b)
    r, b = r[ok] - risk_free_daily, b[ok] - risk_free_daily
    if len(r) < 3:
        return EMPTY
    var_b = float(np.var(b, ddof=1))
    if var_b == 0:
        return EMPTY
    cov = float(np.cov(r, b, ddof=1)[0, 1])
    beta = cov / var_b
    alpha = (float(np.mean(r)) - beta * float(np.mean(b))) * SESSIONS_PER_YEAR
    std_r = float(np.std(r, ddof=1))
    correlation = cov / (std_r * math.sqrt(var_b)) if std_r > 0 else None
    diff = r - b
    te_daily = float(np.std(diff, ddof=1))
    tracking_error = te_daily * math.sqrt(SESSIONS_PER_YEAR)
    information_ratio = (
        float(np.mean(diff)) / te_daily * math.sqrt(SESSIONS_PER_YEAR) if te_daily > 0 else None
    )
    return BenchmarkStats(beta, correlation, alpha, tracking_error, information_ratio)
