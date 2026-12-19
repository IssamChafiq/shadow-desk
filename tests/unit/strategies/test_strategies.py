"""sma_cross and buy_and_hold on hand-computed toy series."""

from __future__ import annotations

import pytest

from _support.panels import TOY_DAYS, bars_frame
from shadowdesk.core.dataview import MarketPanel
from shadowdesk.strategies.sdk import (
    InvalidParamsError,
    StrategyState,
    get_strategy,
    parse_params,
)


def panel(closes: dict[str, list[float]]) -> MarketPanel:
    days = TOY_DAYS[: len(next(iter(closes.values())))]
    frames = {}
    for symbol, values in closes.items():
        present = [(d, c) for d, c in zip(days, values, strict=True) if c == c]  # drop NaN
        frames[symbol] = bars_frame(
            [d for d, _ in present], [c for _, c in present], [c for _, c in present]
        )
    return MarketPanel.from_frames(frames, {}, days)


def decide(strategy_id: str, p: MarketPanel, params: dict[str, int] | None = None):  # type: ignore[no-untyped-def]
    strategy = get_strategy(strategy_id)
    parsed = parse_params(strategy, params or {})
    state: StrategyState = strategy.init_state(parsed)
    return [strategy.on_session_close(p.view(i), state, parsed) for i in range(len(p))]


def test_sma_cross_hand_computed() -> None:
    # fast = 2, slow = 3 on closes 10, 11, 12, 11, 9
    targets = decide("sma_cross", panel({"FAKEA": [10, 11, 12, 11, 9]}), {"fast": 2, "slow": 3})
    assert [dict(t.weights) for t in targets] == [{}, {}, {"FAKEA": 1.0}, {"FAKEA": 1.0}, {}]
    assert targets[1].reasons["FAKEA"] == "insufficient history: 2/3 sessions, flat"
    # Day 3: SMA(2) = 11.50 > SMA(3) = 11.00
    assert targets[2].reasons["FAKEA"].startswith("SMA(2) 11.50 > SMA(3) 11.00: long 100.0%")
    assert targets[2].diagnostics["FAKEA"] == {"sma_fast": 11.5, "sma_slow": 11.0, "close": 12.0}
    # Day 5: SMA(2) = 10.00 <= SMA(3) = 10.67
    assert targets[4].reasons["FAKEA"] == "SMA(2) 10.00 <= SMA(3) 10.67: flat"


def test_sma_cross_equal_weights_and_missing_history() -> None:
    nan = float("nan")
    targets = decide(
        "sma_cross",
        panel({"FAKEA": [10, 11, 12, 13], "FAKEB": [5, 6, 7, 8], "FAKEC": [nan, 1, 2, 3]}),
        {"fast": 2, "slow": 3},
    )
    assert dict(targets[2].weights) == {"FAKEA": 0.5, "FAKEB": 0.5}
    assert "1 of 2 in signal" in targets[2].reasons["FAKEA"]
    assert targets[2].reasons["FAKEC"] == "insufficient history: 2/3 sessions, flat"
    assert dict(targets[3].weights) == pytest.approx(
        {s: 1 / 3 for s in ("FAKEA", "FAKEB", "FAKEC")}
    )


def test_sma_cross_params_and_warmup() -> None:
    strategy = get_strategy("sma_cross")
    assert strategy.warmup_sessions(parse_params(strategy, {})) == 200
    with pytest.raises(InvalidParamsError, match="fast must be shorter"):
        parse_params(strategy, {"fast": 50, "slow": 50})
    with pytest.raises(InvalidParamsError):
        parse_params(strategy, {"fast": 1})
    with pytest.raises(InvalidParamsError):
        parse_params(strategy, {"speed": 3})


def test_buy_and_hold_invests_once_in_symbols_with_data() -> None:
    nan = float("nan")
    targets = decide("buy_and_hold", panel({"FAKEA": [10, 11, 12], "FAKEB": [nan, 5, 6]}))
    first, second, third = targets
    assert first.rebalance and dict(first.weights) == {"FAKEA": 1.0}
    assert first.reasons["FAKEB"] == "no price at inception: never bought"
    assert not second.rebalance and not third.rebalance


def test_buy_and_hold_waits_when_nothing_has_a_price() -> None:
    nan = float("nan")
    targets = decide("buy_and_hold", panel({"FAKEA": [nan, nan, 7], "FAKEB": [nan, 4, 5]}))
    assert not targets[0].rebalance and targets[0].reasons["FAKEA"].startswith("no price yet")
    assert dict(targets[1].weights) == {"FAKEB": 1.0}
    assert not targets[2].rebalance
