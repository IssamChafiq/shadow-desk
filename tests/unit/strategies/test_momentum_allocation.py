"""ts_momentum, xs_momentum, dual_momentum and risk_parity on hand-computed toy series."""

from __future__ import annotations

import datetime as dt
import math
from typing import Any

import pytest

from _support.panels import bars_frame
from shadowdesk.core.dataview import MarketPanel
from shadowdesk.core.types import TargetPortfolio
from shadowdesk.data.calendars import sessions_in_range
from shadowdesk.strategies.sdk import (
    InvalidParamsError,
    StrategyState,
    get_strategy,
    parse_params,
    required_symbols,
    requires_short,
)

#: 2024-01-25 (Thu), 26, 29, 30, 31, then 2024-02-01: a new month at index 5.
START = dt.date(2024, 1, 25)
ANN = math.sqrt(252)


def panel(closes: dict[str, list[float]], start: dt.date = START) -> MarketPanel:
    n = len(next(iter(closes.values())))
    days = sessions_in_range("XNYS", start, start + dt.timedelta(days=3 * n + 10))[:n]
    frames = {}
    for symbol, values in closes.items():
        present = [(d, c) for d, c in zip(days, values, strict=True) if c == c]
        frames[symbol] = bars_frame(
            [d for d, _ in present], [c for _, c in present], [c for _, c in present]
        )
    return MarketPanel.from_frames(frames, {}, days)


def decide(strategy_id: str, p: MarketPanel, params: dict[str, Any]) -> list[TargetPortfolio]:
    strategy = get_strategy(strategy_id)
    parsed = parse_params(strategy, params)
    state: StrategyState = strategy.init_state(parsed)
    return [strategy.on_session_close(p.view(i), state, parsed) for i in range(len(p))]


def pad(values: list[float], n: int = 6) -> list[float]:
    return values + [values[-1]] * (n - len(values))


# ------------------------------------------------------------------ ts_momentum

TS = {"lookback": 2, "vol_window": 2, "target_vol": 0.4}


def test_ts_momentum_hand_computed() -> None:
    p = panel({"FAKEA": pad([100, 110, 99]), "FAKEB": pad([100, 90, 110])})
    t = decide("ts_momentum", p, TS)
    # Days 0-1: 2 and 1 closes short of the 3 needed: nothing marked, so day 2 still rebalances.
    assert t[0].rebalance and dict(t[0].weights) == {}
    assert t[0].reasons["FAKEA"] == "insufficient history: 1/3 sessions, flat"
    # Day 2. A: 99/100 - 1 = -1.0 % -> flat. B: +10.0 %; returns -10 % and +22.22 %,
    # sample std 0.32222 / sqrt(2) = 0.227845, x sqrt(252) = 3.61694; 0.4 / 3.61691 / 2.
    vol_b = (110 / 90 - 1 - (90 / 100 - 1)) / math.sqrt(2) * ANN
    assert vol_b == pytest.approx(3.61694, abs=1e-5)
    assert dict(t[2].weights) == pytest.approx({"FAKEB": 0.4 / vol_b / 2})
    assert t[2].reasons["FAKEA"] == "2-session excess return -1.0% <= 0: flat (long-only)"
    assert t[2].reasons["FAKEB"].startswith("2-session excess return +10.0%: long 5.5%")
    assert t[2].diagnostics["FAKEB"]["excess_return"] == pytest.approx(0.10)
    # Rest of January: keep; 1 February: a new month, rebalance again.
    assert not t[3].rebalance and not t[4].rebalance
    assert t[5].rebalance


def test_ts_momentum_long_short_and_clipping() -> None:
    p = panel({"FAKEA": pad([100, 110, 99]), "FAKEB": pad([100, 101, 103])})
    t = decide("ts_momentum", p, TS | {"long_short": True})
    vol_a = 0.2 / math.sqrt(2) * ANN  # returns +10 % and -10 %
    assert t[2].weights["FAKEA"] == pytest.approx(-0.4 / vol_a / 2)
    assert "short" in t[2].reasons["FAKEA"]
    assert t[2].weights["FAKEB"] == 1.0  # a calm asset: 0.4 / 0.11 / 2 = 1.82, clipped to 1
    strategy = get_strategy("ts_momentum")
    assert requires_short(strategy, parse_params(strategy, {"long_short": True}))
    assert not requires_short(strategy, parse_params(strategy, {}))
    assert strategy.warmup_sessions(parse_params(strategy, {})) == 253


def test_ts_momentum_excess_over_cash() -> None:
    # A 20 % yearly cash rate is a hurdle of 0.2 x 2 / 252 = 0.159 % over 2 sessions.
    p = panel({"FAKEB": pad([100, 100.5, 101])})
    t = decide("ts_momentum", p, TS | {"risk_free_rate": 0.2})
    # +1 % beats it
    assert "FAKEB" in t[2].weights
    p = panel({"FAKEB": pad([100, 100.05, 100.1])})
    t = decide("ts_momentum", p, TS | {"risk_free_rate": 0.2})
    assert dict(t[2].weights) == {}  # +0.1 % < 0.159 %


# ------------------------------------------------------------------ xs_momentum


def test_xs_momentum_ranks_12_1_returns_and_skips_the_last_month() -> None:
    p = panel(
        {
            "FAKEA": [10, 11, 12, 13],  # 12 / 10 - 1 = +20 %
            "FAKEB": [10, 10, 10, 20],  # the jump falls in the skipped session: 0 %
            "FAKEC": [10, 9, 8, 7],  # -20 %
        }
    )
    t = decide("xs_momentum", p, {"lookback": 3, "skip": 1, "top_fraction": 0.5})
    assert dict(t[2].weights) == {}  # 3 of the 4 closes needed
    # ceil(0.5 x 3) = 2 held at 50 %
    assert dict(t[3].weights) == {"FAKEA": 0.5, "FAKEB": 0.5}
    assert t[3].reasons["FAKEA"] == "12-1 return +20.0%, rank 1/3 (top 2): long 50.0%"
    assert t[3].reasons["FAKEC"] == "12-1 return -20.0%, rank 3/3: below the top 2, flat"
    assert t[3].diagnostics["FAKEB"]["momentum_12_1"] == 0.0


def test_xs_momentum_params() -> None:
    strategy = get_strategy("xs_momentum")
    with pytest.raises(InvalidParamsError, match="skip must be shorter"):
        parse_params(strategy, {"lookback": 21, "skip": 21})
    assert strategy.meta.default_universe == "sectors_us"


# ---------------------------------------------------------------- dual_momentum

ROLES = {
    "us_equity": "FAKEUS",
    "intl_equity": "FAKEINTL",
    "tbills": "FAKECASH",
    "bonds": "FAKEBOND",
    "lookback": 2,
}


def test_dual_momentum_holds_the_stronger_equity_when_it_beats_cash() -> None:
    p = panel(
        {
            "FAKEUS": pad([100, 105, 110]),  # +10 %
            "FAKEINTL": pad([100, 100, 104]),  # +4 %
            "FAKECASH": pad([100, 100, 101]),  # +1 %
            "FAKEBOND": pad([100, 100, 100]),
        }
    )
    t = decide("dual_momentum", p, ROLES)
    assert dict(t[2].weights) == {"FAKEUS": 1.0}
    assert t[2].reasons["FAKEUS"] == (
        "FAKEUS +10.0% > FAKEINTL +4.0% and beats FAKECASH +1.0%: hold FAKEUS 100%"
    )
    assert not t[3].rebalance


def test_dual_momentum_falls_back_to_bonds() -> None:
    p = panel(
        {
            "FAKEUS": pad([100, 99, 98]),
            "FAKEINTL": pad([100, 100, 99]),
            "FAKECASH": pad([100, 100, 101]),
            "FAKEBOND": pad([100, 100, 100]),
        }
    )
    t = decide("dual_momentum", p, ROLES)
    assert dict(t[2].weights) == {"FAKEBOND": 1.0}
    assert "equities trend down, hold FAKEBOND 100%" in t[2].reasons["FAKEBOND"]


def test_dual_momentum_roles() -> None:
    strategy = get_strategy("dual_momentum")
    params = parse_params(strategy, {})
    assert required_symbols(strategy, params) == ["SPY", "EFA", "SHY", "IEF"]
    with pytest.raises(InvalidParamsError, match="different symbols"):
        parse_params(strategy, {"bonds": "SPY"})
    with pytest.raises(ValueError, match="needs FAKEINTL, FAKECASH, FAKEBOND"):
        decide("dual_momentum", panel({"FAKEUS": [1.0, 2.0]}), ROLES)


# ------------------------------------------------------------------ risk_parity


def test_risk_parity_inverse_volatility() -> None:
    # A moves +-10 %, B +-5 %: B has half the volatility, so twice the weight.
    p = panel({"FAKEA": pad([100, 110, 99]), "FAKEB": pad([100, 105, 99.75])})
    t = decide("risk_parity", p, {"vol_window": 2})
    assert dict(t[2].weights) == pytest.approx({"FAKEA": 1 / 3, "FAKEB": 2 / 3})
    assert t[2].reasons["FAKEB"].endswith("weight 66.7% (1/vol, 2 assets)")
    assert sum(t[2].weights.values()) == pytest.approx(1.0)
    assert not t[4].rebalance and t[5].rebalance
