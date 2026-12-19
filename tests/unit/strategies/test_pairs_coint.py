"""pairs_coint: the screen, entries, exits and the dollar-neutral legs."""

from __future__ import annotations

import numpy as np
import pytest

from shadowdesk.strategies.sdk import (
    InvalidParamsError,
    bind_universe,
    get_strategy,
    parse_params,
    required_symbols,
    requires_short,
    setup_problem,
)
from shadowdesk.strategies.stat_arb.pairs_coint import PairsCointParams, screen_pair
from unit.strategies.test_momentum_allocation import decide, panel

N = 160
P = {"pairs": [["FAKEY", "FAKEX"]], "formation": 120, "half_life_min": 1}


def cointegrated(shocks: dict[int, float], seed: int = 2) -> dict[str, list[float]]:
    """log y = log x + 0.1 + s, s a fast AR(1) spread (phi 0.6) plus shocks (seed: flat before)."""
    rng = np.random.default_rng(seed)
    log_x = np.log(50) + np.cumsum(rng.normal(0, 0.01, N))
    s = np.zeros(N)
    for t in range(1, N):
        s[t] = 0.6 * s[t - 1] + rng.normal(0, 0.005)  # std of s about 0.0063
    for t, value in shocks.items():
        s[t] = value
    return {"FAKEY": np.exp(log_x + 0.1 + s).tolist(), "FAKEX": np.exp(log_x).tolist()}


def test_screen_passes_a_cointegrated_pair_and_rejects_two_random_walks() -> None:
    p = PairsCointParams.model_validate(P)
    closes = cointegrated({})
    good = screen_pair(
        "FAKEY", "FAKEX", np.log(closes["FAKEY"][-120:]), np.log(closes["FAKEX"][-120:]), p
    )
    assert good.passed
    assert good.pvalue < 0.05 and 1 <= good.half_life <= 60
    assert good.beta == pytest.approx(1.0, abs=0.1)
    assert good.reasons[0].endswith("< 0.05: cointegrated")
    rng = np.random.default_rng(1)
    walk_y = np.cumsum(rng.normal(0, 0.01, 120))
    walk_x = np.cumsum(rng.normal(0, 0.01, 120))
    bad = screen_pair("FAKEY", "FAKEX", walk_y, walk_x, p)
    assert not bad.passed
    assert bad.reasons[0].endswith(">= 0.05: not cointegrated")
    short = screen_pair("FAKEY", "FAKEX", walk_y[:50], walk_x[:50], p)
    assert short.reasons == ["history 50/120 complete sessions: not tested"]


def test_pairs_buy_the_spread_when_y_is_cheap_and_close_on_reversion() -> None:
    t = decide("pairs_coint", panel(cointegrated({N - 2: -0.02, N - 1: 0.0})), P)
    entry, exit_ = t[N - 2], t[N - 1]
    # Dollar-neutral, one pair: 50 % long the cheap leg, 50 % short the rich one.
    assert dict(entry.weights) == {"FAKEY": 0.5, "FAKEX": -0.5}
    reason = entry.reasons["FAKEY"]
    assert reason.startswith("FAKEY/FAKEX z -") and "buy the spread" in reason
    assert reason.endswith("(long FAKEY / short FAKEX, 50.0% each)")
    assert entry.diagnostics["FAKEX"]["FAKEY/FAKEX.z"] < -2
    assert dict(exit_.weights) == {}
    assert "spread reverted, close" in exit_.reasons["FAKEY"]
    assert all("no trade" in r or "history" in r for r in t[N - 3].reasons.values())


def test_pairs_sell_the_spread_and_stop_out() -> None:
    t = decide("pairs_coint", panel(cointegrated({N - 2: 0.02, N - 1: 0.1})), P)
    assert dict(t[N - 2].weights) == {"FAKEY": -0.5, "FAKEX": 0.5}
    assert "|z| > 4, stop out" in t[N - 1].reasons["FAKEY"]
    assert dict(t[N - 1].weights) == {}


def test_pairs_kalman_hedge_trades_too() -> None:
    # The Kalman z-score measures the day's surprise against the filter's forecast.
    t = decide(
        "pairs_coint", panel(cointegrated({N - 2: -0.035, N - 1: 0.0})), P | {"hedge": "kalman"}
    )
    assert dict(t[N - 3].weights) == {}
    assert dict(t[N - 2].weights) == {"FAKEY": 0.5, "FAKEX": -0.5}


def test_pairs_params_and_hooks() -> None:
    strategy = get_strategy("pairs_coint")
    empty = parse_params(strategy, {})
    assert setup_problem(strategy, empty) is not None
    bound = bind_universe(strategy, empty, [("KO", "PEP"), ("V", "MA")])
    assert bound.pairs == [("KO", "PEP"), ("V", "MA")]  # type: ignore[attr-defined]
    assert setup_problem(strategy, bound) is None
    assert required_symbols(strategy, bound) == ["KO", "MA", "PEP", "V"]
    assert requires_short(strategy, bound)
    given = parse_params(strategy, {"pairs": [["xle", "xop"]]})
    assert bind_universe(strategy, given, [("KO", "PEP")]) is given
    for bad in ({"pairs": [["KO", "KO"]]}, {"entry_z": 5}, {"break_pvalue": 0.01}):
        with pytest.raises(InvalidParamsError):
            parse_params(strategy, bad)
