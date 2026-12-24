"""The NautilusTrader adapter must trade exactly as the reference engine does."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import polars as pl
import pytest

pytest.importorskip("nautilus_trader")

from nautilus_trader.model.enums import AccountType

from _support.panels import synthetic_market
from shadowdesk.core.dataview import MarketPanel
from shadowdesk.core.types import FillTiming
from shadowdesk.data.schema import PriceBasis
from shadowdesk.engines import nautilus_adapter
from shadowdesk.engines.base import EngineRequest, RunResult, RunStoppedError
from shadowdesk.engines.desk import EngineMismatchError
from shadowdesk.engines.nautilus_adapter import NautilusEngine
from shadowdesk.engines.reference import ReferenceEngine
from unit.engines.test_backtrader_engine import _crossing_zero
from unit.engines.test_desk import _assert_same_run, _request


def _assert_same_prices(mine: RunResult, reference: RunResult) -> None:
    _assert_same_run(mine, reference)
    for a, b in zip(mine.fills, reference.fills, strict=True):
        assert a.fill_price == pytest.approx(b.fill_price, rel=1e-6)
        assert a.commission == b.commission


def _account_types(monkeypatch: pytest.MonkeyPatch) -> list[AccountType]:
    """Record the account type of every venue the adapter creates."""
    seen: list[AccountType] = []

    class Recording(nautilus_adapter.engine.BacktestEngine):
        def add_venue(self, venue, oms_type, account_type, *args, **kwargs):
            seen.append(account_type)
            super().add_venue(venue, oms_type, account_type, *args, **kwargs)

    monkeypatch.setattr(nautilus_adapter.engine, "BacktestEngine", Recording)
    return seen


@pytest.mark.parametrize("timing", list(FillTiming))
@pytest.mark.parametrize("case", ["sma_cross", "zscore_mr"])
def test_nautilus_matches_the_reference(case: str, timing: FillTiming) -> None:
    result = NautilusEngine().run(_request(case, timing))

    _assert_same_prices(result, ReferenceEngine().run(_request(case, timing)))
    assert result.engine == "nautilus"
    if case == "zscore_mr":
        assert any(p.quantity < 0 for p in result.positions)


def test_a_long_only_run_uses_a_cash_account(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _account_types(monkeypatch)

    def request() -> EngineRequest:
        return _request("sma_cross", allow_short=False)

    _assert_same_prices(NautilusEngine().run(request()), ReferenceEngine().run(request()))
    assert seen == [AccountType.CASH]


def test_two_runs_work_in_one_process(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _account_types(monkeypatch)
    first = NautilusEngine().run(_request("sma_cross", allow_short=False))
    second = NautilusEngine().run(_request("sma_cross", allow_short=False))
    third = NautilusEngine().run(_request("zscore_mr"))

    assert second.fills == first.fills
    assert second.equity == first.equity
    assert third.fills
    assert seen == [AccountType.CASH, AccountType.CASH, AccountType.MARGIN]


def test_an_order_that_crosses_zero_pays_one_minimum_fee() -> None:
    def request() -> EngineRequest:
        return _request("ts_momentum", commission_min=50.0, commission_bps=0.1)

    result = NautilusEngine().run(request())
    crossing = _crossing_zero(result.fills)
    assert crossing, "no order crossed zero in this case"
    assert {f.commission for f in crossing} == {50.0}
    _assert_same_run(result, ReferenceEngine().run(request()))


def test_sessions_before_the_first_bar_are_run() -> None:
    bars, actions, days = synthetic_market()
    late = {
        symbol: frame.filter(pl.col("session_date") >= days[30]) for symbol, frame in bars.items()
    }
    panel = MarketPanel.from_frames(late, actions, days)

    def request() -> EngineRequest:
        return _request("sma_cross", panel=panel, start_index=0)

    result = NautilusEngine().run(request())
    assert result.sessions[0] == days[0]
    _assert_same_run(result, ReferenceEngine().run(request()))


def test_an_order_the_exchange_refuses_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    # Give a run that sells short a cash account, which refuses short sales.
    cash_only = SimpleNamespace(CASH=AccountType.CASH, MARGIN=AccountType.CASH)
    monkeypatch.setattr(nautilus_adapter.engine, "AccountType", cash_only)
    monkeypatch.setattr(nautilus_adapter.engine, "_MARGIN_LEVERAGE", None)
    with pytest.raises(EngineMismatchError, match="NautilusTrader did not execute"):
        NautilusEngine().run(_request("zscore_mr"))


def test_cancellation_stops_the_run() -> None:
    calls: list[int] = []

    def should_stop() -> bool:
        calls.append(1)
        return len(calls) > 3

    with pytest.raises(RunStoppedError):
        NautilusEngine().run(replace(_request(), should_stop=should_stop))
    assert len(calls) == 4
    assert NautilusEngine().run(_request()).fills  # the stopped run left nothing behind


def test_raw_prices_are_refused() -> None:
    with pytest.raises(ValueError, match="adjusted prices only"):
        NautilusEngine().run(replace(_request(), price_basis=PriceBasis.RAW_WITH_ACTIONS))
