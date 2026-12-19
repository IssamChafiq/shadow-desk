"""Synthetic market panels for engine, strategy and look-ahead tests (symbols start with FAKE)."""

from __future__ import annotations

import datetime as dt

import numpy as np
import polars as pl

from _support.market import make_actions
from shadowdesk.core.dataview import MarketPanel
from shadowdesk.data.calendars import sessions_in_range

D = dt.date

#: The hand-checked toy of docs/EXECUTION.md: six sessions, a dividend and a 2-for-1 split.
TOY_DAYS = [
    D(2024, 1, 2),
    D(2024, 1, 3),
    D(2024, 1, 4),
    D(2024, 1, 5),
    D(2024, 1, 8),
    D(2024, 1, 9),
]
TOY_OPEN_CLOSE = [(100, 100), (101, 102), (102, 103), (51.5, 52), (53, 54), (54, 55)]


def bars_frame(
    days: list[dt.date], opens: list[float], closes: list[float], volume: int = 1_000_000
) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "session_date": days,
            "open": [float(o) for o in opens],
            "high": [float(max(o, c)) * 1.01 for o, c in zip(opens, closes, strict=True)],
            "low": [float(min(o, c)) * 0.99 for o, c in zip(opens, closes, strict=True)],
            "close": [float(c) for c in closes],
            "volume": [volume] * len(days),
        },
        schema_overrides={"session_date": pl.Date, "volume": pl.Int64},
    )


def toy_panel() -> MarketPanel:
    bars = bars_frame(TOY_DAYS, [o for o, _ in TOY_OPEN_CLOSE], [c for _, c in TOY_OPEN_CLOSE])
    actions = make_actions([(TOY_DAYS[2], "dividend", 0.5), (TOY_DAYS[3], "split", 2.0)])
    return MarketPanel.from_frames({"FAKEA": bars}, {"FAKEA": actions}, TOY_DAYS)


FIXTURE_START = D(2018, 1, 2)
FIXTURE_END = D(2020, 12, 31)


def synthetic_market(
    start: dt.date = FIXTURE_START,
    end: dt.date = FIXTURE_END,
    *,
    symbols: int = 4,
    seed: int = 11,
) -> tuple[dict[str, pl.DataFrame], dict[str, pl.DataFrame], list[dt.date]]:
    """Random-walk bars with trends, dividends, a split and a reverse split.

    ``FAKE00`` pays quarterly dividends and splits 2-for-1; ``FAKE01`` has a
    1-for-4 reverse split; the last symbol only lists a year after ``start``.
    """
    days = sessions_in_range("XNYS", start, end)
    rng = np.random.default_rng(seed)
    bars: dict[str, pl.DataFrame] = {}
    actions: dict[str, pl.DataFrame] = {}
    for k in range(symbols):
        symbol = f"FAKE{k:02d}"
        drift = 0.0008 * np.sin(np.arange(len(days)) / 90 + k)  # alternating trends
        closes = 50 * (1 + k) * np.exp(np.cumsum(drift + rng.normal(0, 0.012, len(days))))
        opens = closes * (1 + rng.normal(0, 0.003, len(days)))
        sym_days = days
        if k == symbols - 1:
            cut = 252
            sym_days, opens, closes = days[cut:], opens[cut:], closes[cut:]
        rows: list[tuple[dt.date, str, float]] = []
        if k == 0:
            split_at = len(sym_days) // 2
            opens[split_at:] /= 2
            closes[split_at:] /= 2
            rows.append((sym_days[split_at], "split", 2.0))
            for q in range(63, len(sym_days), 63):
                rows.append((sym_days[q], "dividend", round(float(closes[q - 1]) * 0.005, 4)))
        if k == 1:
            reverse_at = len(sym_days) // 3
            opens[reverse_at:] *= 4
            closes[reverse_at:] *= 4
            rows.append((sym_days[reverse_at], "split", 0.25))
        bars[symbol] = bars_frame(list(sym_days), opens.tolist(), closes.tolist())
        actions[symbol] = make_actions(sorted(rows))
    return bars, actions, days


def truncate(
    bars: dict[str, pl.DataFrame], actions: dict[str, pl.DataFrame], last: dt.date
) -> tuple[dict[str, pl.DataFrame], dict[str, pl.DataFrame]]:
    """Everything an observer standing at the close of ``last`` could know."""
    return (
        {s: b.filter(pl.col("session_date") <= last) for s, b in bars.items()},
        {s: a.filter(pl.col("ex_date") <= last) for s, a in actions.items()},
    )
