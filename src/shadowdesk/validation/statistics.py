"""Multiple-testing correction of a Sharpe ratio (Bailey & Lopez de Prado, 2014).

Try enough configurations and one of them shows a good Sharpe ratio by luck
alone. The Deflated Sharpe Ratio (DSR) asks whether a result beats that luck:
it is the Probabilistic Sharpe Ratio measured against the best Sharpe expected
among the trials if none of them had any skill, instead of against 0.

Everything here works on the scale of daily returns, except where a parameter
says it is annualised.
"""

from __future__ import annotations

import math
from statistics import NormalDist

from shadowdesk.analytics.metrics import SESSIONS_PER_YEAR

EULER_MASCHERONI = 0.5772156649015329
_NORMAL = NormalDist()


def expected_max_sharpe(trials: int, daily_variance: float | None) -> float:
    """The highest daily Sharpe ratio expected by luck alone among ``trials`` configurations.

    ``daily_variance`` is the variance of the trials' non-annualised Sharpe
    ratios: the more they differ, the further the luckiest one lands from 0.
    The trials are treated as independent, which overstates the luck when they
    are similar (the safe direction). With one trial nothing was selected, and
    without a variance there is nothing to measure the luck with: both give 0.
    """
    if trials <= 1 or daily_variance is None or daily_variance <= 0:
        return 0.0
    g = EULER_MASCHERONI
    z = (1.0 - g) * _NORMAL.inv_cdf(1.0 - 1.0 / trials) + g * _NORMAL.inv_cdf(
        1.0 - 1.0 / (trials * math.e)
    )
    return math.sqrt(daily_variance) * z


def deflated_sharpe(
    *,
    sharpe: float | None,
    sessions: int,
    skewness: float | None,
    excess_kurtosis: float | None,
    benchmark_daily: float,
) -> float | None:
    """The probability that the true Sharpe ratio beats ``benchmark_daily``.

    Units: ``sharpe`` is **annualised** (as stored in a run's metrics, over 252
    sessions), ``benchmark_daily`` is a **per day** Sharpe ratio, normally
    :func:`expected_max_sharpe`; ``sessions`` counts daily returns, ``skewness``
    and ``excess_kurtosis`` (0 for a normal distribution) describe those returns.

    Economic meaning: with the luck benchmark of a family of trials this is the
    DSR, the confidence that the result is more than the best of many tries. A
    short, negatively skewed or fat-tailed record earns less of it. With a
    benchmark of 0 it equals the Probabilistic Sharpe Ratio. ``None`` when it
    cannot be computed: under 3 sessions, a missing Sharpe or moment, or
    moments for which the estimate has no positive variance.
    """
    if sharpe is None or skewness is None or excess_kurtosis is None or sessions < 3:
        return None
    sr = sharpe / math.sqrt(SESSIONS_PER_YEAR)
    kurtosis = excess_kurtosis + 3.0
    denominator = 1.0 - skewness * sr + (kurtosis - 1.0) / 4.0 * sr**2
    if denominator <= 0:
        return None
    return _NORMAL.cdf((sr - benchmark_daily) * math.sqrt(sessions - 1) / math.sqrt(denominator))
