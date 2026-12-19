from __future__ import annotations

import numpy as np
import pytest

from shadowdesk.strategies import indicators as ind

X = np.array([1.0, 2.0, 3.0, 4.0, 5.0])


def test_sma_and_last_sma() -> None:
    np.testing.assert_allclose(ind.sma(X, 3), [np.nan, np.nan, 2.0, 3.0, 4.0])
    assert ind.last_sma(X, 2) == 4.5
    assert np.isnan(ind.last_sma(X, 6))
    assert np.isnan(ind.sma(X, 6)).all()


def test_ema_seeds_with_the_sma_then_smooths() -> None:
    # span 3 -> alpha 0.5: seed mean(1, 2, 3) = 2; then 0.5 x 4 + 0.5 x 2 = 3; then 4.
    np.testing.assert_allclose(ind.ema(X, 3), [np.nan, np.nan, 2.0, 3.0, 4.0])
    gap = np.array([1.0, 2.0, np.nan, 3.0, 4.0, 5.0])
    # span 2 -> alpha 2/3; the NaN restarts the seed: mean(3, 4) = 3.5, then 2/3 x 5 + 1/3 x 3.5
    np.testing.assert_allclose(ind.ema(gap, 2), [np.nan, 1.5, np.nan, np.nan, 3.5, 4.5])


def test_rolling_std_and_returns() -> None:
    np.testing.assert_allclose(ind.rolling_std(X, 3), [np.nan, np.nan, 1.0, 1.0, 1.0])
    np.testing.assert_allclose(ind.rolling_std(X, 2, ddof=0), [np.nan, 0.5, 0.5, 0.5, 0.5])
    np.testing.assert_allclose(
        ind.simple_returns(np.array([100.0, 110.0, 99.0])), [np.nan, 0.1, -0.1]
    )


def test_window_validation() -> None:
    with pytest.raises(ValueError, match="window"):
        ind.sma(X, 0)
    with pytest.raises(ValueError, match="ddof"):
        ind.rolling_std(X, 1)


def test_wilder_smoothing_seeds_then_moves_one_window_th() -> None:
    np.testing.assert_allclose(ind.wilder(X, 2), [np.nan, 1.5, 2.25, 3.125, 4.0625])


def test_rsi_by_hand() -> None:
    # diffs 1, 1, -1, 1; window 2: gains seed 1 -> 0.5 -> 0.75, losses 0 -> 0.5 -> 0.25
    close = np.array([1.0, 2.0, 3.0, 2.0, 3.0])
    np.testing.assert_allclose(ind.rsi(close, 2), [np.nan, np.nan, 100.0, 50.0, 75.0])
    np.testing.assert_allclose(ind.rsi(np.ones(4), 2), [np.nan, np.nan, 50.0, 50.0])


def test_true_range_and_atr_by_hand() -> None:
    h, lo, c = np.array([10.0, 11, 12]), np.array([8.0, 9, 9]), np.array([9.0, 10, 11])
    np.testing.assert_allclose(ind.true_range(h, lo, c), [2.0, 2.0, 3.0])
    np.testing.assert_allclose(ind.atr(h, lo, c, 2), [np.nan, 2.0, 2.5])
    # A gap up: the range starts at the previous close.
    np.testing.assert_allclose(
        ind.true_range(np.array([10.0, 15]), np.array([9.0, 14]), np.array([10.0, 14.5])),
        [1.0, 5.0],
    )


def test_adx_by_hand() -> None:
    h = np.array([10.0, 11, 12, 11, 13])
    lo = np.array([9.0, 10, 11, 10, 12])
    c = np.array([9.5, 10.5, 11.5, 10.5, 12.5])
    # +DM 1,1,0,2; -DM 0,0,1,0; TR 1.5,1.5,1.5,2.5 -> DX 100, 0, 66.67 -> ADX 50, 58.33
    np.testing.assert_allclose(
        ind.adx(h, lo, c, 2), [np.nan, np.nan, np.nan, 50.0, 175.0 / 3.0], rtol=1e-12
    )


def test_adx_of_a_steady_trend_is_100() -> None:
    up = np.arange(60, dtype=float)
    assert ind.adx(up + 1, up, up + 0.5, 14)[-1] == pytest.approx(100.0)


def test_zscore_and_bollinger() -> None:
    x = np.array([1.0, 2.0, 3.0, 4.0, 10.0])
    std = np.std([2.0, 3.0, 4.0, 10.0])
    assert ind.zscore(x, 4)[-1] == pytest.approx((10.0 - 4.75) / std)
    assert np.isnan(ind.zscore(np.ones(5), 3)[-1])  # flat window: undefined, not infinite
    mid, upper, lower = ind.bollinger(x, 4, 2.0)
    assert mid[-1] == 4.75
    assert upper[-1] == pytest.approx(4.75 + 2 * std)
    assert lower[-1] == pytest.approx(4.75 - 2 * std)


def test_keltner_is_ema_plus_minus_atr() -> None:
    rng = np.random.default_rng(1)
    c = 100 + np.cumsum(rng.normal(0, 1, 60))
    h, lo = c + 1, c - 1
    mid, upper, lower = ind.keltner(h, lo, c, 20, 2.0, 10)
    np.testing.assert_allclose(mid, ind.ema(c, 20))
    width = 2.0 * ind.atr(h, lo, c, 10)
    np.testing.assert_allclose((upper - mid)[19:], width[19:])
    np.testing.assert_allclose((mid - lower)[19:], width[19:])


def test_ewma_vol_by_hand() -> None:
    r = np.array([0.01, -0.01, 0.02, np.nan])
    # seed mean(1e-4, 1e-4); then 0.5 x 1e-4 + 0.5 x 4e-4 = 2.5e-4; a NaN keeps it.
    np.testing.assert_allclose(
        ind.ewma_vol(r, 0.5, 2), [np.nan, 0.01, np.sqrt(2.5e-4), np.sqrt(2.5e-4)]
    )


def test_ewma_cov_matches_ewma_vol_on_the_diagonal() -> None:
    rng = np.random.default_rng(2)
    r = rng.normal(0, 0.01, (80, 3))
    cov = ind.ewma_cov(r, 0.94, 20)
    for j in range(3):
        assert np.sqrt(cov[j, j]) == pytest.approx(ind.ewma_vol(r[:, j], 0.94, 20)[-1])
    np.testing.assert_allclose(cov, cov.T)
    with pytest.raises(ValueError, match="rows"):
        ind.ewma_cov(r[:5], 0.94, 20)


def test_ols_recovers_a_line() -> None:
    x = np.arange(10, dtype=float)
    fit = ind.ols(3.0 + 2.0 * x, x)
    assert fit.alpha == pytest.approx(3.0) and fit.beta == pytest.approx(2.0)
    np.testing.assert_allclose(fit.residuals, 0.0, atol=1e-12)


def test_kalman_hedge_learns_the_ratio_and_is_causal() -> None:
    rng = np.random.default_rng(4)
    x = 50 + np.cumsum(rng.normal(0, 1, 400))
    y = 1.5 * x + 4.0 + rng.normal(0, 0.1, 400)
    k = ind.kalman_hedge(y, x, delta=1e-4, obs_var=0.01)
    assert k.beta[-1] == pytest.approx(1.5, abs=0.1)
    assert abs(k.error[-50:]).mean() < 0.5  # the fitted line tracks y closely
    part = ind.kalman_hedge(y[:200], x[:200], delta=1e-4, obs_var=0.01)
    np.testing.assert_array_equal(part.beta, k.beta[:200])
    np.testing.assert_array_equal(part.error, k.error[:200])
    assert (k.error_std[np.isfinite(k.error_std)] > 0).all()


def test_engle_granger_matches_statsmodels() -> None:
    from statsmodels.tsa.stattools import coint

    rng = np.random.default_rng(5)
    x = 100 + np.cumsum(rng.normal(0, 1, 300))
    spread = np.zeros(300)
    for t in range(1, 300):
        spread[t] = 0.8 * spread[t - 1] + rng.normal(0, 1)
    y = 0.7 * x + 10 + spread
    for lags in (0, 1, 3):
        ours = ind.engle_granger(y, x, lags)
        tstat, pvalue, _ = coint(y, x, maxlag=lags, autolag=None)
        assert ours.tstat == pytest.approx(tstat, rel=1e-9)
        assert ours.pvalue == pytest.approx(pvalue, rel=1e-9)
    assert ind.engle_granger(y, x).pvalue < 0.01
    walk = 100 + np.cumsum(rng.normal(0, 1, 300))
    assert ind.engle_granger(walk, x).pvalue > 0.05


def test_half_life() -> None:
    assert ind.half_life(np.array([8.0, 4.0, 2.0, 1.0, 0.5])) == pytest.approx(1.0)
    assert ind.half_life(np.array([1.0, 2.0, 4.0, 8.0])) == float("inf")


def test_adx_last_matches_adx_column_by_column() -> None:
    rng = np.random.default_rng(8)
    close = 100 + np.cumsum(rng.normal(0, 1, (150, 4)), axis=0)
    high, low = close + rng.uniform(0.1, 1, close.shape), close - rng.uniform(0.1, 1, close.shape)
    close[:30, 3] = np.nan  # a late listing takes the scalar path
    high[:30, 3] = low[:30, 3] = np.nan
    expected = [ind.adx(high[:, j], low[:, j], close[:, j], 14)[-1] for j in range(4)]
    np.testing.assert_allclose(ind.adx_last(high, low, close, 14), expected, rtol=1e-9)
    assert np.isnan(ind.adx_last(high[:20], low[:20], close[:20], 14)).all()
