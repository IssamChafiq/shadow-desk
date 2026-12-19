"""zscore_mr, rsi2_mr and bollinger_mr on hand-computed toy series."""

from __future__ import annotations

import pytest

from shadowdesk.strategies.sdk import get_strategy, parse_params, requires_short
from unit.strategies.test_momentum_allocation import decide, panel

# In these panels open = close, high = close x 1.01 and low = close x 0.99.

ZS = {"window": 3, "entry_z": 1.0, "exit_z": 0.0, "max_holding": 3, "atr_window": 2, "atr_mult": 1}


def test_zscore_mr_enters_below_minus_z_and_exits_on_reversion() -> None:
    t = decide("zscore_mr", panel({"FAKEA": [10, 11, 10, 7, 8, 11, 11]}), ZS)
    assert t[0].reasons["FAKEA"] == "insufficient history for z(3), flat"
    # Day 2: [10, 11, 10] -> z = -0.33 / 0.471 = -0.71, inside +-1
    assert t[2].reasons["FAKEA"] == "z -0.71 within +-1: flat"
    # Day 3: [11, 10, 7] -> mean 9.333, population std 1.6997, z = -1.37.
    # True ranges 0.2, 1.11, 1.1, 3.07; Wilder ATR(2) 0.655 -> 0.8775 -> 1.97375.
    assert dict(t[3].weights) == {"FAKEA": 1.0}
    assert t[3].reasons["FAKEA"] == "z -1.37 < -1 (stop 5.03): enter long 100.0% (slot 1/1)"
    assert t[3].diagnostics["FAKEA"]["atr"] == pytest.approx(1.97375)
    assert t[3].diagnostics["FAKEA"]["stop"] == pytest.approx(7 - 1.97375)
    # Day 4: [10, 7, 8] -> z = -0.27 < 0: hold
    assert dict(t[4].weights) == {"FAKEA": 1.0}
    assert t[4].reasons["FAKEA"].startswith("z -0.27, waiting for the reversion: hold long")
    # Day 5: [7, 8, 11] -> mean 8.667, std 1.6997, z = 1.37 > 0: exit
    assert dict(t[5].weights) == {}
    assert t[5].reasons["FAKEA"] == "z 1.37 back past +0.00: exit, flat"


def test_zscore_mr_time_stop_and_atr_stop() -> None:
    timed = decide("zscore_mr", panel({"FAKEA": [10, 11, 10, 7, 8]}), ZS | {"max_holding": 1})
    assert timed[4].reasons["FAKEA"] == "time stop after 1 sessions (z -0.27): exit, flat"
    stopped = decide("zscore_mr", panel({"FAKEA": [10, 11, 10, 7, 5]}), ZS)
    assert stopped[4].reasons["FAKEA"] == "close 5.00 hit the ATR stop 5.03: exit, flat"


def test_zscore_mr_short_side_and_slots() -> None:
    t = decide(
        "zscore_mr",
        panel({"FAKEA": [10, 9, 10, 13, 12], "FAKEB": [10, 10.5, 10, 10.5, 10]}),
        ZS | {"short": True},
    )
    assert t[3].weights["FAKEA"] == -0.5  # z = +1.37 > 1: short one slot of 1/2
    assert "enter short 50.0% (slot 1/2)" in t[3].reasons["FAKEA"]
    strategy = get_strategy("zscore_mr")
    assert requires_short(strategy, parse_params(strategy, {"short": True}))
    assert strategy.warmup_sessions(parse_params(strategy, {})) == 140


RSI = {"rsi_window": 2, "entry_below": 30, "exit_above": 50, "trend_window": 10, "max_holding": 2}
UP = [10.0 + i for i in range(11)]  # 10 ... 20


def test_rsi2_mr_buys_a_pullback_in_an_uptrend_and_exits_on_strength() -> None:
    t = decide("rsi2_mr", panel({"FAKEA": [*UP, 17, 19]}), RSI)
    # Day 11: diff -3. Wilder(2) gains 1 -> 0.5, losses 0 -> 1.5: RSI 25.
    # SMA(10) of 12 ... 20 and 17 = 16.1 < 17.
    assert dict(t[11].weights) == {"FAKEA": 1.0}
    assert t[11].reasons["FAKEA"] == (
        "RSI(2) 25.0 < 30 and close 17.00 > SMA(10) 16.10: enter long 100.0% (slot 1/1)"
    )
    # Day 12: diff +2 -> gains 1.25, losses 0.75: RSI 62.5 > 50
    assert t[12].reasons["FAKEA"] == "RSI(2) 62.5 > 50: exit, flat"
    assert dict(t[12].weights) == {}


def test_rsi2_mr_time_stop_and_trend_filter() -> None:
    t = decide("rsi2_mr", panel({"FAKEA": [*UP, 17, 16.9, 16.8]}), RSI)
    assert t[12].reasons["FAKEA"].startswith("RSI(2) 23.8, waiting for the bounce: hold long")
    assert t[13].reasons["FAKEA"] == "time stop after 2 sessions (RSI(2) 21.7): exit, flat"
    down = decide("rsi2_mr", panel({"FAKEA": UP[::-1]}), RSI)
    assert down[10].reasons["FAKEA"] == (
        "RSI(2) 0.0 < 30 but close 10.00 <= SMA(10) 14.50 (downtrend): flat"
    )


BB = {"window": 3, "k": 1.0, "adx_window": 2, "adx_max": 100.0}
ZIGZAG = [10, 11, 10, 11, 10, 8, 10.5]


def test_bollinger_mr_enters_below_the_band_in_a_range_and_exits_at_the_middle() -> None:
    t = decide("bollinger_mr", panel({"FAKEA": ZIGZAG}), BB)
    # Day 5: [11, 10, 8] -> mean 9.667, std 1.2472, lower band 8.42 > 8
    assert dict(t[5].weights) == {"FAKEA": 1.0}
    assert t[5].reasons["FAKEA"].startswith("close 8.00 < lower band 8.42 and ADX ")
    assert t[5].diagnostics["FAKEA"]["band_low"] == pytest.approx(9.6667 - 1.2472, abs=1e-4)
    # Day 6: [10, 8, 10.5] -> middle 9.5 <= 10.5
    assert t[6].reasons["FAKEA"] == "close 10.50 back at the middle band 9.50: exit, flat"


def test_bollinger_mr_adx_gate_blocks_trending_markets() -> None:
    t = decide("bollinger_mr", panel({"FAKEA": ZIGZAG}), BB | {"adx_max": 0.001})
    assert dict(t[5].weights) == {}
    assert "(trending): flat" in t[5].reasons["FAKEA"]
    assert t[4].reasons["FAKEA"].startswith("close 10.00 >= lower band")
