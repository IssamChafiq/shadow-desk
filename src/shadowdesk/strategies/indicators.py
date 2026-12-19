"""Causal indicators: the value at index ``t`` uses inputs at ``t`` and before only.

Every function takes a 1-D array ordered oldest first and returns an array of
the same length, NaN where the window is not yet full or contains a NaN. No
function here may look at later elements: the look-ahead suite checks this by
truncation (``f(x[:t+1])[t] == f(x)[t]``).
"""

from __future__ import annotations

from dataclasses import dataclass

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


def wilder(values: FloatArray, window: int) -> FloatArray:
    """Wilder's smoothing (a running mean with ``alpha = 1 / window``), seeded by the first SMA.

    J. Welles Wilder used it for RSI, ATR and ADX (1978). It is an exponential
    average that forgets slowly: a ``window`` of 14 weighs today at 1/14. A NaN
    restarts the seed, like :func:`ema`.
    """
    _check_window(window)
    x = np.asarray(values, dtype=np.float64)
    out = np.full(len(x), np.nan)
    prev = np.nan
    run = 0
    for i, value in enumerate(x):
        if np.isnan(value):
            prev, run = np.nan, 0
            continue
        run += 1
        if run < window:
            continue
        if run == window:
            prev = float(np.mean(x[i - window + 1 : i + 1]))
        else:
            prev = prev + (value - prev) / window
        out[i] = prev
    return out


def rsi(close: FloatArray, window: int = 14) -> FloatArray:
    """Relative Strength Index (Wilder), between 0 and 100.

    The share of recent price moves that were up, smoothed: RSI = 100 - 100 / (1 + RS)
    with RS = average gain / average loss. A very low RSI(2), such as 6, says the
    last two sessions fell hard; short-horizon mean reversion bets on a bounce.
    100 when there was no loss, 50 when the price did not move at all.
    """
    _check_window(window)
    x = np.asarray(close, dtype=np.float64)
    diff = np.full(len(x), np.nan)
    if len(x) > 1:
        diff[1:] = np.diff(x)
    gains = np.where(np.isnan(diff), np.nan, np.maximum(diff, 0.0))
    losses = np.where(np.isnan(diff), np.nan, np.maximum(-diff, 0.0))
    avg_gain = wilder(gains, window)
    avg_loss = wilder(losses, window)
    with np.errstate(divide="ignore", invalid="ignore"):
        out = 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)
    no_loss = avg_loss == 0.0
    out[no_loss] = np.where(avg_gain[no_loss] == 0.0, 50.0, 100.0)
    return out


def true_range(high: FloatArray, low: FloatArray, close: FloatArray) -> FloatArray:
    """The day's full price range, including any gap from the previous close.

    ``max(high - low, |high - prev close|, |low - prev close|)``; the first
    value has no previous close and is ``high - low``.
    """
    h = np.asarray(high, dtype=np.float64)
    lo = np.asarray(low, dtype=np.float64)
    c = np.asarray(close, dtype=np.float64)
    out = h - lo
    if len(c) > 1:
        prev = c[:-1]
        out[1:] = np.fmax(out[1:], np.fmax(np.abs(h[1:] - prev), np.abs(lo[1:] - prev)))
        bad = np.isnan(prev)
        out[1:][bad] = np.nan
    return out


def atr(high: FloatArray, low: FloatArray, close: FloatArray, window: int = 14) -> FloatArray:
    """Average True Range: Wilder-smoothed :func:`true_range`, in price units.

    A typical daily move. A stop "3 ATR below the entry" sits three ordinary days
    of noise away, so it adapts to how volatile the asset is.
    """
    return wilder(true_range(high, low, close), window)


def adx(high: FloatArray, low: FloatArray, close: FloatArray, window: int = 14) -> FloatArray:
    """Average Directional Index (Wilder), between 0 and 100: how strongly prices trend.

    It measures trend *strength*, not direction. Above 25 the market is usually
    trending (trend rules work better); below 20 it is ranging (mean reversion
    works better). The first value appears after ``2 * window`` sessions.
    """
    _check_window(window)
    h = np.asarray(high, dtype=np.float64)
    lo = np.asarray(low, dtype=np.float64)
    n = len(h)
    plus_dm = np.full(n, np.nan)
    minus_dm = np.full(n, np.nan)
    tr = np.full(n, np.nan)
    if n > 1:
        up = h[1:] - h[:-1]
        down = lo[:-1] - lo[1:]
        plus_dm[1:] = np.where((up > down) & (up > 0), up, 0.0)
        minus_dm[1:] = np.where((down > up) & (down > 0), down, 0.0)
        bad = np.isnan(up) | np.isnan(down)
        plus_dm[1:][bad] = np.nan
        minus_dm[1:][bad] = np.nan
        tr[1:] = true_range(h, lo, close)[1:]
    sm_plus = wilder(plus_dm, window)
    sm_minus = wilder(minus_dm, window)
    sm_tr = wilder(tr, window)
    with np.errstate(divide="ignore", invalid="ignore"):
        di_plus = 100.0 * sm_plus / sm_tr
        di_minus = 100.0 * sm_minus / sm_tr
        dx = 100.0 * np.abs(di_plus - di_minus) / (di_plus + di_minus)
    flat = (sm_tr == 0.0) | (di_plus + di_minus == 0.0)
    dx[flat] = 0.0  # no range or no directional move: no trend
    return wilder(dx, window)


def _wilder_columns(x: FloatArray, window: int) -> FloatArray:
    """:func:`wilder` of every column of a NaN-free 2-D array, vectorised with ``lfilter``."""
    from scipy.signal import lfilter

    out = np.full(x.shape, np.nan)
    if len(x) < window:
        return out
    seed = x[:window].mean(axis=0)
    out[window - 1] = seed
    if len(x) > window:
        decay = 1.0 - 1.0 / window
        filtered = lfilter(
            [1.0 / window], [1.0, -decay], x[window:], axis=0, zi=(decay * seed)[None, :]
        )[0]
        out[window:] = filtered
    return out


def adx_last(high: FloatArray, low: FloatArray, close: FloatArray, window: int = 14) -> FloatArray:
    """The latest :func:`adx` of every column of ``sessions x symbols`` arrays.

    Columns without gaps are computed together (one vectorised Wilder recursion);
    a column with a NaN falls back to :func:`adx`. Same definition, same values up
    to floating-point rounding: used where ADX is needed for many symbols every
    session (the regime gate).
    """
    _check_window(window)
    h = np.asarray(high, dtype=np.float64)
    lo = np.asarray(low, dtype=np.float64)
    c = np.asarray(close, dtype=np.float64)
    out = np.full(h.shape[1], np.nan)
    if len(h) < 2 * window + 1:
        return out
    complete = np.isfinite(h).all(axis=0) & np.isfinite(lo).all(axis=0) & np.isfinite(c).all(axis=0)
    for j in np.flatnonzero(~complete):
        out[j] = adx(h[:, j], lo[:, j], c[:, j], window)[-1]
    if not complete.any():
        return out
    hh, ll, cc = h[:, complete], lo[:, complete], c[:, complete]
    up = hh[1:] - hh[:-1]
    down = ll[:-1] - ll[1:]
    plus_dm = np.where((up > down) & (up > 0), up, 0.0)
    minus_dm = np.where((down > up) & (down > 0), down, 0.0)
    prev = cc[:-1]
    tr = np.maximum(hh[1:] - ll[1:], np.maximum(np.abs(hh[1:] - prev), np.abs(ll[1:] - prev)))
    sm_plus = _wilder_columns(plus_dm, window)
    sm_minus = _wilder_columns(minus_dm, window)
    sm_tr = _wilder_columns(tr, window)
    with np.errstate(divide="ignore", invalid="ignore"):
        di_plus = 100.0 * sm_plus / sm_tr
        di_minus = 100.0 * sm_minus / sm_tr
        dx = 100.0 * np.abs(di_plus - di_minus) / (di_plus + di_minus)
    dx[(sm_tr == 0.0) | (di_plus + di_minus == 0.0)] = 0.0
    valid = dx[window - 1 :]
    out[complete] = _wilder_columns(valid, window)[-1]
    return out


def zscore(values: FloatArray, window: int = 20) -> FloatArray:
    """How many standard deviations the value sits from its rolling mean.

    ``(x - SMA) / std`` with the population standard deviation (as in Bollinger
    bands). A z-score of -2 means the price is two "typical deviations" below its
    recent average: unusually cheap if the series tends to come back. NaN when
    the window is flat (std 0).
    """
    mean = sma(values, window)
    std = rolling_std(values, window, ddof=0) if window > 1 else np.full(len(values), np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        out = (np.asarray(values, dtype=np.float64) - mean) / std
    out[~np.isfinite(out)] = np.nan
    return out


def bollinger(
    values: FloatArray, window: int = 20, k: float = 2.0
) -> tuple[FloatArray, FloatArray, FloatArray]:
    """Bollinger bands: ``(middle, upper, lower)`` = SMA and SMA ± k population std.

    With k = 2 a normal series closes outside a band about 5 % of the time; a close
    below the lower band is "stretched" to the downside.
    """
    mid = sma(values, window)
    std = rolling_std(values, window, ddof=0)
    return mid, mid + k * std, mid - k * std


def keltner(
    high: FloatArray,
    low: FloatArray,
    close: FloatArray,
    window: int = 20,
    k: float = 2.0,
    atr_window: int = 10,
) -> tuple[FloatArray, FloatArray, FloatArray]:
    """Keltner channels: ``(middle, upper, lower)`` = EMA(close) ± k ATR.

    Provided as an indicator only: no strategy trades it.
    """
    mid = ema(close, window)
    width = atr(high, low, close, atr_window)
    return mid, mid + k * width, mid - k * width


def ewma_vol(returns: FloatArray, lam: float = 0.94, min_periods: int = 20) -> FloatArray:
    """RiskMetrics EWMA daily volatility: ``s2[t] = lam * s2[t-1] + (1 - lam) * r[t]^2``.

    Recent shocks weigh most (with lam = 0.94 a day's weight halves in about 11
    sessions), so the estimate reacts quickly when markets get rough. Seeded by the
    mean square of the first ``min_periods`` returns. A NaN return leaves the
    variance unchanged. Daily, not annualised (multiply by sqrt(252)).
    """
    if not 0.0 < lam < 1.0:
        raise ValueError("lam must be in (0, 1)")
    _check_window(min_periods)
    r = np.asarray(returns, dtype=np.float64)
    out = np.full(len(r), np.nan)
    var = np.nan
    seen: list[float] = []
    for i, value in enumerate(r):
        if np.isnan(value):
            if not np.isnan(var):
                out[i] = np.sqrt(var)
            continue
        if np.isnan(var):
            seen.append(float(value))
            if len(seen) == min_periods:
                var = float(np.mean(np.square(seen)))
                out[i] = np.sqrt(var)
            continue
        var = lam * var + (1.0 - lam) * value * value
        out[i] = np.sqrt(var)
    return out


def ewma_cov(returns: FloatArray, lam: float = 0.94, min_periods: int = 20) -> FloatArray:
    """EWMA covariance matrix of the last row, from a ``sessions x assets`` return matrix.

    Zero-mean RiskMetrics estimator, seeded by the mean outer product of the first
    ``min_periods`` rows, then ``cov = lam * cov + (1 - lam) * r r'`` for each later
    row (computed in one weighted sum). NaN returns count as 0 (the asset did not
    trade, so it neither moved nor co-moved). Raises if there are fewer rows than
    ``min_periods``. The ex-ante volatility of weights ``w`` is ``sqrt(w @ cov @ w)``.
    """
    if not 0.0 < lam < 1.0:
        raise ValueError("lam must be in (0, 1)")
    r = np.nan_to_num(np.asarray(returns, dtype=np.float64), nan=0.0)
    if r.ndim != 2 or len(r) < min_periods:
        raise ValueError(f"need at least {min_periods} rows of returns")
    seed = r[:min_periods]
    later = r[min_periods:]
    k = len(later)
    cov = (lam**k) * (seed.T @ seed) / min_periods
    if k:
        weights = (1.0 - lam) * lam ** np.arange(k - 1, -1, -1, dtype=np.float64)
        cov = cov + (later * weights[:, None]).T @ later
    return np.asarray(cov, dtype=np.float64)


@dataclass(frozen=True, slots=True)
class OlsFit:
    """``y = alpha + beta * x + residual`` fitted by least squares."""

    alpha: float
    beta: float
    residuals: FloatArray


def ols(y: FloatArray, x: FloatArray) -> OlsFit:
    """Ordinary least squares of ``y`` on a constant and ``x`` (both 1-D, no NaN).

    In a pair, ``beta`` is the hedge ratio: how many units of ``x`` offset one
    unit of ``y``; the residual is the spread we expect to mean-revert.
    """
    yy = np.asarray(y, dtype=np.float64)
    xx = np.asarray(x, dtype=np.float64)
    if len(yy) != len(xx) or len(yy) < 3:
        raise ValueError("ols needs two series of equal length, at least 3")
    design = np.column_stack([np.ones(len(xx)), xx])
    coef, *_ = np.linalg.lstsq(design, yy, rcond=None)
    alpha, beta = float(coef[0]), float(coef[1])
    return OlsFit(alpha, beta, yy - alpha - beta * xx)


@dataclass(frozen=True, slots=True)
class KalmanHedge:
    """Kalman-filtered hedge ratio, one value per session (all causal)."""

    beta: FloatArray
    alpha: FloatArray
    error: FloatArray
    """Forecast error of ``y`` made before seeing it (the spread surprise)."""
    error_std: FloatArray
    """Standard deviation of that forecast error; ``error / error_std`` is a z-score."""


def kalman_hedge(
    y: FloatArray,
    x: FloatArray,
    delta: float = 1e-4,
    obs_var: float = 1e-3,
    initial_var: float = 1.0,
) -> KalmanHedge:
    """A 2-state Kalman filter on ``y = beta * x + alpha + noise`` (Chan 2013, ch. 3).

    The hedge ratio and the intercept drift slowly as a random walk (speed set by
    ``delta``), and the filter updates them after each session's prices. Unlike a
    rolling OLS it has no window edge, so one old price leaving the window never
    jolts the ratio. Sessions with a NaN price are skipped (state unchanged, NaN out).
    The filter starts from zero with a wide ``initial_var`` (a diffuse prior), so the
    first sessions pin the ratio quickly; ``obs_var`` is the spread's own noise.
    """
    if delta <= 0 or delta >= 1 or obs_var <= 0 or initial_var <= 0:
        raise ValueError("delta must be in (0, 1), obs_var and initial_var positive")
    yy = np.asarray(y, dtype=np.float64)
    xx = np.asarray(x, dtype=np.float64)
    n = len(yy)
    beta = np.full(n, np.nan)
    alpha = np.full(n, np.nan)
    error = np.full(n, np.nan)
    error_std = np.full(n, np.nan)
    state = np.zeros(2)
    cov = initial_var * np.eye(2)
    drift = delta / (1.0 - delta) * np.eye(2)
    for t in range(n):
        if np.isnan(yy[t]) or np.isnan(xx[t]):
            continue
        obs = np.array([xx[t], 1.0])
        pred_cov = cov + drift
        forecast = float(obs @ state)
        q = float(obs @ pred_cov @ obs) + obs_var
        e = float(yy[t]) - forecast
        gain = pred_cov @ obs / q
        state = state + gain * e
        cov = pred_cov - np.outer(gain, obs) @ pred_cov
        beta[t], alpha[t] = state[0], state[1]
        error[t], error_std[t] = e, np.sqrt(q)
    return KalmanHedge(beta, alpha, error, error_std)


@dataclass(frozen=True, slots=True)
class CointegrationTest:
    """Engle-Granger two-step test of ``y`` against ``x``."""

    alpha: float
    beta: float
    tstat: float
    """ADF t-statistic of the residual spread: more negative = more mean-reverting."""
    pvalue: float
    """MacKinnon (1994) approximate p-value: below 0.05 suggests the pair is cointegrated."""
    residuals: FloatArray


def engle_granger(y: FloatArray, x: FloatArray, lags: int = 1) -> CointegrationTest:
    """Engle-Granger cointegration test (1987) with a fixed ADF lag.

    Step 1 regresses ``y`` on ``x``; step 2 runs an augmented Dickey-Fuller test
    without constant on the residual spread. Two prices are cointegrated when the
    spread between them keeps coming back to its mean even though each price
    wanders: that is the economic link a pairs trade bets on. Matches
    ``statsmodels.tsa.stattools.coint(y, x, maxlag=lags, autolag=None)``.
    """
    from statsmodels.tsa.adfvalues import mackinnonp

    if lags < 0:
        raise ValueError("lags must be >= 0")
    fit = ols(y, x)
    e = fit.residuals
    de = np.diff(e)
    nobs = len(de) - lags
    if nobs < 10:
        raise ValueError("series too short for the test")
    columns = [e[lags:-1]]
    for k in range(1, lags + 1):
        columns.append(de[lags - k : len(de) - k])
    design = np.column_stack(columns)
    target = de[lags:]
    coef, *_ = np.linalg.lstsq(design, target, rcond=None)
    resid = target - design @ coef
    dof = nobs - design.shape[1]
    sigma2 = float(resid @ resid) / dof
    xtx_inv = np.linalg.inv(design.T @ design)
    se = np.sqrt(sigma2 * xtx_inv[0, 0])
    tstat = float(coef[0] / se) if se > 0 else float("-inf")
    pvalue = float(mackinnonp(tstat, regression="c", N=2))
    return CointegrationTest(fit.alpha, fit.beta, tstat, pvalue, e)


def half_life(spread: FloatArray) -> float:
    """Sessions for a deviation of the spread to halve, from an AR(1) fit.

    Regress the change of the spread on its previous level: ``ds = a + b * s[t-1]``.
    With ``rho = 1 + b`` the deviation shrinks by ``rho`` each session, so it halves
    after ``-ln 2 / ln rho`` sessions. ``inf`` when the spread does not revert
    (``b >= 0``). A half-life of 5-60 sessions is fast enough to trade, slow enough
    to be more than noise.
    """
    s = np.asarray(spread, dtype=np.float64)
    if len(s) < 3:
        raise ValueError("half_life needs at least 3 values")
    fit = ols(np.diff(s), s[:-1])
    rho = 1.0 + fit.beta
    if fit.beta >= 0 or rho <= 0:
        return float("inf")
    return float(-np.log(2.0) / np.log(rho))
