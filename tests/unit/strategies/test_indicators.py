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
