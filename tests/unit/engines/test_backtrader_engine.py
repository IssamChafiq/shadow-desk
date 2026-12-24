"""The Backtrader adapter must trade exactly as the reference engine does."""

from __future__ import annotations

import subprocess
import sys
from collections import defaultdict
from dataclasses import replace

import pytest

from shadowdesk.core.types import Fill, FillTiming, Side
from shadowdesk.data.schema import PriceBasis
from shadowdesk.engines import backtrader_adapter
from shadowdesk.engines.backtrader_adapter import BacktraderEngine
from shadowdesk.engines.base import EngineRequest, RunStoppedError
from shadowdesk.engines.desk import EngineMismatchError
from shadowdesk.engines.reference import ReferenceEngine
from unit.engines.test_desk import _assert_same_run, _request


@pytest.mark.parametrize("timing", list(FillTiming))
@pytest.mark.parametrize("case", ["sma_cross", "zscore_mr"])
def test_backtrader_matches_the_reference(case: str, timing: FillTiming) -> None:
    result = BacktraderEngine().run(_request(case, timing))
    reference = ReferenceEngine().run(_request(case, timing))

    _assert_same_run(result, reference)
    assert result.engine == "backtrader"
    for mine, theirs in zip(result.fills, reference.fills, strict=True):
        assert mine.fill_price == pytest.approx(theirs.fill_price, rel=1e-6)
        assert mine.commission == theirs.commission
    if case == "zscore_mr":
        assert any(p.quantity < 0 for p in result.positions)


def _crossing_zero(fills: list[Fill]) -> list[Fill]:
    """Fills that turn a long position into a short one, or the reverse."""
    held: defaultdict[str, float] = defaultdict(float)
    crossing = []
    for fill in fills:
        before = held[fill.symbol]
        held[fill.symbol] += fill.quantity if fill.side is Side.BUY else -fill.quantity
        if before * held[fill.symbol] < 0:
            crossing.append(fill)
    return crossing


def test_an_order_that_crosses_zero_pays_one_minimum_fee() -> None:
    def request() -> EngineRequest:
        return _request("ts_momentum", commission_min=50.0, commission_bps=0.1)

    result = BacktraderEngine().run(request())
    crossing = _crossing_zero(result.fills)
    assert crossing, "no order crossed zero in this case"
    assert {f.commission for f in crossing} == {50.0}
    _assert_same_run(result, ReferenceEngine().run(request()))


def test_an_order_the_broker_cannot_pay_for_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    # Leave the broker a tenth of the capital the desk believes it has.
    monkeypatch.setattr(backtrader_adapter.engine, "CREDIT_MULTIPLE", -0.9)
    with pytest.raises(EngineMismatchError, match=r"did not execute .*Margin"):
        BacktraderEngine().run(_request())


def test_cancellation_stops_the_run() -> None:
    calls: list[int] = []

    def should_stop() -> bool:
        calls.append(1)
        return len(calls) > 3

    with pytest.raises(RunStoppedError):
        BacktraderEngine().run(replace(_request(), should_stop=should_stop))
    assert len(calls) == 4


def test_raw_prices_are_refused() -> None:
    with pytest.raises(ValueError, match="adjusted prices only"):
        BacktraderEngine().run(replace(_request(), price_basis=PriceBasis.RAW_WITH_ACTIONS))


def test_the_adapter_loads_no_plotting() -> None:
    code = (
        "import sys, shadowdesk.engines.backtrader_adapter\n"
        "loaded = [m for m in sys.modules if m.startswith(('matplotlib', 'backtrader.plot'))]\n"
        "sys.exit(', '.join(loaded) or 0)\n"
    )
    done = subprocess.run(  # noqa: S603 - our own interpreter and code
        [sys.executable, "-c", code], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
