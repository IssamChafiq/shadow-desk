"""Column layouts of the market-data store.

Every frame that crosses a module boundary in ``shadowdesk.data`` uses one of
these schemas, so a provider, the store and the quality checks always agree on
names and dtypes.
"""

from __future__ import annotations

from enum import StrEnum

import polars as pl


class PriceBasis(StrEnum):
    """How prices are presented on read.

    ``adjusted``: back-adjusted for splits and dividends, so the series behaves
    like a total-return index. A strategy that reads it sees the return an
    investor who reinvested every dividend would have earned. The default for
    research backtests. Historical values change every time a new dividend is
    paid, because each payment rescales everything before it.

    ``raw_with_actions``: prices exactly as they traded on the day, plus the list
    of corporate actions. The engine credits dividends as cash on the ex-date and
    rescales positions on splits. The default for paper accounts, because the
    past never changes, so a recorded journal stays reproducible.
    """

    ADJUSTED = "adjusted"
    RAW_WITH_ACTIONS = "raw_with_actions"


class ActionType(StrEnum):
    """Corporate-action kinds that change prices without changing investor wealth."""

    DIVIDEND = "dividend"
    """Cash paid per share. On the ex-date the price drops by about this amount."""
    SPLIT = "split"
    """Share split: ``value`` new shares per old share (4.0 = 4-for-1, 0.125 = 1-for-8 reverse)."""


#: Bars as stored on disk, one file per provider and symbol.
BAR_SCHEMA: dict[str, pl.DataType] = {
    "session_date": pl.Date(),
    "open": pl.Float64(),
    "high": pl.Float64(),
    "low": pl.Float64(),
    "close": pl.Float64(),
    "volume": pl.Int64(),
    "currency": pl.String(),
    "exchange": pl.String(),
    "ingested_at": pl.Datetime("us", "UTC"),
}

#: Bars as returned by a provider: raw (unadjusted) OHLCV, before store metadata is added.
PROVIDER_BAR_SCHEMA: dict[str, pl.DataType] = {
    "session_date": pl.Date(),
    "open": pl.Float64(),
    "high": pl.Float64(),
    "low": pl.Float64(),
    "close": pl.Float64(),
    "volume": pl.Int64(),
}

#: Corporate actions, one file per symbol. ``value`` is cash per share for a dividend
#: (in the symbol's currency, in the raw share count of the ex-date) and the split ratio
#: for a split.
ACTION_SCHEMA: dict[str, pl.DataType] = {
    "ex_date": pl.Date(),
    "type": pl.String(),
    "value": pl.Float64(),
}

PRICE_COLUMNS = ("open", "high", "low", "close")


def empty_provider_bars() -> pl.DataFrame:
    return pl.DataFrame(schema=PROVIDER_BAR_SCHEMA)


def empty_actions() -> pl.DataFrame:
    return pl.DataFrame(schema=ACTION_SCHEMA)


def conform(df: pl.DataFrame, schema: dict[str, pl.DataType]) -> pl.DataFrame:
    """Select and cast ``df`` to ``schema`` exactly; a missing column is a bug, not a default."""
    missing = [c for c in schema if c not in df.columns]
    if missing:
        raise ValueError(f"frame is missing columns {missing}")
    return df.select([pl.col(name).cast(dtype) for name, dtype in schema.items()])
