"""The pairs screen on stored data: which candidate pairs pass, and why.

It runs the same :func:`~shadowdesk.strategies.stat_arb.pairs_coint.screen_pair`
the strategy runs each session, on the ``formation`` sessions that end at
``as_of``, so what the page shows is exactly what a backtest would have seen
that day.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

import numpy as np
import polars as pl

from shadowdesk.core.dataview import MarketPanel
from shadowdesk.data.calendars import calendar_for_symbol, previous_session, sessions_in_range
from shadowdesk.data.schema import PriceBasis
from shadowdesk.data.service import DataService
from shadowdesk.strategies.stat_arb.pairs_coint import PairsCointParams, PairScreen, screen_pair


class PairsScreenError(ValueError):
    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field
        self.message = message


@dataclass(frozen=True, slots=True)
class PairsScreenResult:
    as_of: dt.date
    formation: int
    screens: list[PairScreen]


def screen_pairs(
    data: DataService,
    pairs: list[tuple[str, str]],
    params: PairsCointParams,
    as_of: dt.date | None = None,
) -> PairsScreenResult:
    """Screen ``pairs`` on point-in-time adjusted closes up to ``as_of`` (default: latest)."""
    if not pairs:
        raise PairsScreenError("pairs", "no pairs to screen")
    symbols = sorted({s for pair in pairs for s in pair})
    calendars = {calendar_for_symbol(s) for s in symbols}
    if len(calendars) != 1:
        raise PairsScreenError("pairs", "the pairs span several exchange calendars")
    calendar = calendars.pop()
    missing = [s for s in symbols if data.store.primary_provider(s) is None]
    if missing:
        raise PairsScreenError("pairs", f"no stored data for {', '.join(missing)}: ingest first")
    last = as_of or data.store.latest_session()
    if last is None:
        raise PairsScreenError("as_of", "no stored data")
    first = previous_session(calendar, last, params.formation + 5)
    days = sessions_in_range(calendar, first, last)
    if not days:
        raise PairsScreenError("as_of", f"{last} has no trading session")
    bars: dict[str, pl.DataFrame] = {}
    actions: dict[str, pl.DataFrame] = {}
    for symbol in symbols:
        result = data.store.get_bars(symbol, end=days[-1], basis=PriceBasis.RAW_WITH_ACTIONS)
        bars[symbol] = result.bars
        actions[symbol] = result.actions
    view = MarketPanel.from_frames(bars, actions, days).view(len(days) - 1)
    screens = [
        screen_pair(
            y,
            x,
            np.log(view.history(y, "close", params.formation)),
            np.log(view.history(x, "close", params.formation)),
            params,
        )
        for y, x in pairs
    ]
    return PairsScreenResult(view.as_of, params.formation, screens)
