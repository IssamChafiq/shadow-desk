"""Overlays that follow changing holdings must not grow the panel's subset cache."""

from __future__ import annotations

import datetime as dt
import pickle

from _support.panels import synthetic_market
from lookahead.test_truncation import _desk_like
from shadowdesk.core.dataview import MarketPanel
from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.data.schema import PriceBasis
from shadowdesk.engines.base import EngineRequest
from shadowdesk.engines.reference import ReferenceEngine
from shadowdesk.strategies.overlays.stack import StackParams


def test_a_stack_run_caches_only_its_sleeve_universes() -> None:
    bars, actions, days = synthetic_market()
    panel = MarketPanel.from_frames(bars, actions, days)
    # ensemble, drawdown brake and a GARCH volatility target all read the held symbols
    stack = _desk_like()
    size = len(pickle.dumps(panel))
    result = ReferenceEngine().run(
        EngineRequest(
            panel=panel,
            strategy=stack,
            params=StackParams(),
            execution=ExecutionConfig(impact_k=0.3, allow_short=True),
            price_basis=PriceBasis.ADJUSTED,
            initial_capital_cents=10_000_000,
            start_index=min(stack.warmup_sessions(StackParams()), len(days) // 4),
        )
    )
    # the holdings really change: more distinct sets than sleeves
    books: dict[dt.date, list[str]] = {}
    for record in result.targets:
        if record.weight:
            books.setdefault(record.as_of, []).append(record.symbol)
    assert len({frozenset(b) for b in books.values()}) > len(stack.sleeves)
    assert any(p.values.get("drawdown_brake.on") == 1.0 for p in result.stack)
    assert len(panel._subsets) <= len(stack.sleeves)
    assert len(pickle.dumps(panel)) == size
