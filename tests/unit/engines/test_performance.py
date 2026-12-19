"""The reference engine runs 10 years x 30 symbols in about 2 s on a laptop.

Measured at 1.6-1.8 s on the development machine (sma_cross, both price bases).
The bound here is looser so a busy machine does not make the suite flaky; a
real regression (a per-symbol Python loop, say) is several times slower.
"""

from __future__ import annotations

import datetime as dt
import time

import numpy as np
import polars as pl
import pytest

from _support.panels import bars_frame
from shadowdesk.core.dataview import MarketPanel
from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.data.calendars import sessions_in_range
from shadowdesk.data.schema import PriceBasis
from shadowdesk.engines.base import EngineRequest
from shadowdesk.engines.reference import ReferenceEngine
from shadowdesk.strategies.sdk import get_strategy, parse_params

BUDGET_S = 4.0


@pytest.mark.parametrize("basis", list(PriceBasis))
def test_ten_years_thirty_symbols(basis: PriceBasis) -> None:
    days = sessions_in_range("XNYS", dt.date(2014, 1, 2), dt.date(2023, 12, 29))
    rng = np.random.default_rng(7)
    bars: dict[str, pl.DataFrame] = {}
    for k in range(30):
        closes = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.012, len(days))))
        opens = closes * (1 + rng.normal(0, 0.002, len(days)))
        bars[f"FAKE{k:02d}"] = bars_frame(days, opens.tolist(), closes.tolist())
    panel = MarketPanel.from_frames(bars, {}, days)
    strategy = get_strategy("sma_cross")
    started = time.perf_counter()
    result = ReferenceEngine().run(
        EngineRequest(
            panel,
            strategy,
            parse_params(strategy, {}),
            ExecutionConfig(),
            basis,
            10_000_000,
            start_index=200,
        )
    )
    elapsed = time.perf_counter() - started
    assert len(result.equity) == len(days) - 200 and result.fills
    assert elapsed < BUDGET_S, f"{elapsed:.2f} s"
