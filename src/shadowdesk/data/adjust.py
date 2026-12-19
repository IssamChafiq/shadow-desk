"""Price adjustments for splits and dividends.

Two transformations live here:

* :func:`unsplit` turns a provider's *split-adjusted* series back into the raw
  prices that actually traded. Yahoo divides every price before a split by the
  split ratio. Multiplying them back gives the true raw series, which never
  changes after the fact.
* :func:`back_adjust` builds the ``adjusted`` price basis from raw bars and
  corporate actions. Every price before an ex-date is scaled down so the
  mechanical drop on the ex-date disappears. What remains approximates a
  total-return series.

Both functions are pure. They only use actions dated on or before the last bar
they are given. So adjusting a series truncated at date *t* gives exactly what
was knowable at *t*, which is the point-in-time property the look-ahead suite
relies on.
"""

from __future__ import annotations

import bisect
import datetime as dt
from dataclasses import dataclass

import polars as pl

from shadowdesk.data.schema import PRICE_COLUMNS, ActionType


@dataclass(frozen=True, slots=True)
class AdjustmentNote:
    """An action that could not be applied, kept so nothing is skipped silently."""

    ex_date: dt.date
    type: str
    value: float
    reason: str


@dataclass(frozen=True, slots=True)
class AdjustmentEvent:
    """One applicable corporate action, as multiplicative factors.

    ``price_factor`` multiplies every price *before* ``ex_date``;
    ``volume_factor`` multiplies every volume before it. The ``kind`` and
    ``value`` are kept so the engine can also act on the event (a dividend
    credited as cash, a split changing the share count).
    """

    ex_date: dt.date
    kind: str
    value: float
    price_factor: float
    volume_factor: float


def adjustment_events(
    dates: list[dt.date], closes: list[float | None], actions: pl.DataFrame
) -> tuple[list[AdjustmentEvent], list[AdjustmentNote]]:
    """Turn raw actions into back-adjustment factors, causally.

    ``dates`` and ``closes`` are one symbol's sorted raw sessions. Each factor
    only uses the close of the session before its ex-date, so it is known on
    the ex-date itself: nothing here looks ahead. Actions after the last date
    are ignored; actions that cannot be applied become notes.
    """
    notes: list[AdjustmentNote] = []
    events: list[AdjustmentEvent] = []
    if not dates:
        return events, notes
    last = dates[-1]
    for ex_date, kind, value in (
        actions.sort("ex_date").select("ex_date", "type", "value").iter_rows()
    ):
        if ex_date > last:
            continue  # not yet knowable at the end of this series
        prev_idx = bisect.bisect_left(dates, ex_date) - 1
        if prev_idx < 0:
            notes.append(AdjustmentNote(ex_date, kind, value, "no bar before the ex-date"))
            continue
        if kind == ActionType.SPLIT.value:
            if value <= 0:
                notes.append(AdjustmentNote(ex_date, kind, value, "non-positive split ratio"))
                continue
            events.append(AdjustmentEvent(ex_date, kind, value, 1.0 / value, value))
        elif kind == ActionType.DIVIDEND.value:
            prev_close = closes[prev_idx]
            if value <= 0 or prev_close is None or value >= prev_close:
                notes.append(
                    AdjustmentNote(ex_date, kind, value, "dividend not in (0, previous close)")
                )
                continue
            events.append(AdjustmentEvent(ex_date, kind, value, 1.0 - value / prev_close, 1.0))
        else:
            notes.append(AdjustmentNote(ex_date, kind, value, "unknown action type"))
    return events, notes


def _split_factor_expr(splits: pl.DataFrame, date_col: str) -> pl.Expr:
    """Product of the ratios of all splits strictly after each row's date."""
    factor = pl.lit(1.0)
    for ex_date, ratio in splits.select("ex_date", "value").iter_rows():
        factor = factor * pl.when(pl.col(date_col) < ex_date).then(ratio).otherwise(1.0)
    return factor


def splits_of(actions: pl.DataFrame) -> pl.DataFrame:
    return actions.filter(pl.col("type") == ActionType.SPLIT.value).sort("ex_date")


def dividends_of(actions: pl.DataFrame) -> pl.DataFrame:
    return actions.filter(pl.col("type") == ActionType.DIVIDEND.value).sort("ex_date")


def unsplit(bars: pl.DataFrame, splits: pl.DataFrame) -> pl.DataFrame:
    """Undo a provider's split adjustment so prices and volumes are as traded.

    Before a 4-for-1 split a share costs 4x as much and 4x fewer shares trade.
    A split-adjusted series hides that by dividing old prices by 4. Here prices
    before each split are multiplied by its ratio and volumes divided by it.

    ``bars`` needs ``session_date`` plus OHLC and ``volume``; ``splits`` needs
    ``ex_date`` and ``value`` (ratio). Prices on the ex-date itself are already
    post-split, so only strictly earlier rows are touched.
    """
    if splits.is_empty():
        return bars
    factor = _split_factor_expr(splits, "session_date")
    return bars.with_columns(
        *[(pl.col(c) * factor).alias(c) for c in PRICE_COLUMNS],
        (pl.col("volume").cast(pl.Float64) / factor).round(0).cast(pl.Int64).alias("volume"),
    )


def unsplit_dividends(dividends: pl.DataFrame, splits: pl.DataFrame) -> pl.DataFrame:
    """Express split-adjusted dividends per raw share of their ex-date.

    Yahoo reports a 2012 Apple dividend of $2.65 as $0.0946 (2.65 / 28) because
    of the later 7-for-1 and 4-for-1 splits. The cash really paid was $2.65 per share held then.
    """
    if splits.is_empty() or dividends.is_empty():
        return dividends
    factor = _split_factor_expr(splits, "ex_date")
    return dividends.with_columns((pl.col("value") * factor).alias("value"))


def back_adjust(
    raw_bars: pl.DataFrame, actions: pl.DataFrame
) -> tuple[pl.DataFrame, list[AdjustmentNote]]:
    """Build the ``adjusted`` price basis from raw bars and corporate actions.

    Economic meaning: on a dividend ex-date the share price drops by roughly the
    dividend, but the holder lost nothing (the cash arrives separately). On a
    split the price drops by the ratio, but the holder now owns more shares.
    Back-adjustment rescales all *earlier* prices so these mechanical drops vanish.
    Day-to-day changes then measure what an investor really earned with
    dividends reinvested.

    Factors (the Yahoo / CRSP convention, so results are comparable with the
    "Adj Close" most people know):

    * dividend ``D`` with previous close ``C``: ``f = 1 - D / C``
    * split with ratio ``r``: ``f = 1 / r`` (volumes are multiplied by ``r``)

    The adjusted price at *t* is ``raw(t)`` times the product of the factors of all
    ex-dates after *t*. The return across a dividend becomes ``raw(t) / (C - D)``.
    This approximates the exact total return ``(raw(t) + D) / C``, and the
    difference is second order in ``D / C``.

    Actions after the last bar are ignored, which keeps the result point-in-time.
    Actions that cannot be applied are returned as notes, not dropped silently:
    one with no earlier bar, or a dividend at or above the previous close.
    """
    if raw_bars.is_empty():
        return raw_bars, []
    bars = raw_bars.sort("session_date")
    events, notes = adjustment_events(
        bars["session_date"].to_list(), bars["close"].to_list(), actions
    )

    price_factor = pl.lit(1.0)
    volume_factor = pl.lit(1.0)
    for ev in events:
        ex_date, pf, vf = ev.ex_date, ev.price_factor, ev.volume_factor
        before = pl.col("session_date") < ex_date
        price_factor = price_factor * pl.when(before).then(pf).otherwise(1.0)
        volume_factor = volume_factor * pl.when(before).then(vf).otherwise(1.0)

    adjusted = bars.with_columns(
        *[(pl.col(c) * price_factor).alias(c) for c in PRICE_COLUMNS],
        (pl.col("volume").cast(pl.Float64) * volume_factor).round(0).cast(pl.Int64).alias("volume"),
    )
    return adjusted, notes
