"""Point-in-time market data: the only way strategies read prices.

:class:`MarketPanel` aligns the raw bars of every symbol of a run on one
session axis, together with the corporate actions. :meth:`MarketPanel.view`
hands a strategy a :class:`DataView` bounded by ``as_of``. Any attempt to read
a later date raises :class:`LookAheadError`.

Point-in-time adjusted prices
-----------------------------
Back-adjusted prices change every time a dividend is paid: the price of
2015 "as adjusted in 2025" includes ten years of later dividends. A strategy
deciding in 2015 must not see them. The panel therefore stores, per symbol,
the cumulative adjustment factor ``C(t)``: the product of all dividend and
split factors with an ex-date on or before session ``t``. The adjusted price of
session ``t`` as seen on ``as_of`` is::

    raw(t) x C(as_of) / C(t)

which multiplies ``raw(t)`` by the factors of the ex-dates in ``(t, as_of]``
and nothing later. Truncating the data after ``as_of`` leaves this number
bit-for-bit identical, which the truncation-invariance suite relies on.
"""

from __future__ import annotations

import bisect
import datetime as dt
import itertools
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, fields
from typing import Any, Literal

import numpy as np
import numpy.typing as npt
import polars as pl

from shadowdesk.data.adjust import AdjustmentEvent, AdjustmentNote, adjustment_events

Field = Literal["open", "high", "low", "close", "volume"]
FIELDS: tuple[Field, ...] = ("open", "high", "low", "close", "volume")
PRICE_FIELDS: tuple[Field, ...] = ("open", "high", "low", "close")

FloatArray = npt.NDArray[np.float64]

MAX_SUBSETS = 64
"""Symbol subsets one panel keeps (least recently used out first)."""


class LookAheadError(RuntimeError):
    """A read beyond ``as_of``: the strategy tried to use the future."""


@dataclass(frozen=True, slots=True)
class PanelEvent:
    """A corporate action on the session it takes effect (its ex-date)."""

    symbol: str
    event: AdjustmentEvent


@dataclass(frozen=True, slots=True)
class PanelNote:
    symbol: str
    message: str


def _read_only(array: FloatArray) -> FloatArray:
    array.flags.writeable = False
    return array


@dataclass(frozen=True, slots=True, eq=False)
class MarketPanel:
    """Raw bars of several symbols on a common session axis (NaN where no bar)."""

    sessions: tuple[dt.date, ...]
    symbols: tuple[str, ...]
    raw: Mapping[Field, FloatArray]
    """``raw[field][i, j]``: field of symbol ``j`` on session ``i`` as traded."""
    base: Mapping[Field, FloatArray]
    """``raw / C(t)`` (prices) and ``volume / V(t)``: multiply by ``C(as_of)`` to adjust."""
    price_factor: FloatArray
    """``C(t)``: cumulative price adjustment factor, shape ``(sessions, symbols)``."""
    volume_factor: FloatArray
    events: Mapping[int, tuple[PanelEvent, ...]]
    """Corporate actions keyed by the session index of their ex-date."""
    notes: tuple[PanelNote, ...] = ()
    _session_index: Mapping[dt.date, int] = field(default_factory=dict)
    _symbol_index: Mapping[str, int] = field(default_factory=dict)
    _subsets: dict[tuple[str, ...], MarketPanel] = field(default_factory=dict)

    @classmethod
    def from_frames(
        cls,
        bars: Mapping[str, pl.DataFrame],
        actions: Mapping[str, pl.DataFrame],
        sessions: Sequence[dt.date],
    ) -> MarketPanel:
        """Build a panel from raw bars and actions per symbol.

        Bars outside ``sessions`` are dropped with a note (a quality check
        already flags them). Actions are applied causally: each factor only uses
        the close before its ex-date, and actions after the last bar are ignored.
        """
        days = tuple(sessions)
        if any(b <= a for a, b in itertools.pairwise(days)):
            raise ValueError("sessions must be strictly increasing")
        symbols = tuple(bars)
        n, m = len(days), len(symbols)
        index = {d: i for i, d in enumerate(days)}
        raw = {f: np.full((n, m), np.nan) for f in FIELDS}
        price_factor = np.ones((n, m))
        volume_factor = np.ones((n, m))
        events: dict[int, list[PanelEvent]] = {}
        notes: list[PanelNote] = []
        last_day = days[-1] if days else None

        for j, symbol in enumerate(symbols):
            frame = bars[symbol].sort("session_date")
            if last_day is not None:
                frame = frame.filter(pl.col("session_date") <= last_day)
            dates: list[dt.date] = frame["session_date"].to_list()
            rows = [index.get(d) for d in dates]
            off = [d for d, r in zip(dates, rows, strict=True) if r is None and d >= days[0]]
            if off:
                notes.append(PanelNote(symbol, f"{len(off)} bar(s) on non-session dates ignored"))
            keep = [k for k, r in enumerate(rows) if r is not None]
            idx = np.array([rows[k] for k in keep], dtype=np.int64)
            for f in FIELDS:
                values = frame[f].cast(pl.Float64).to_numpy()
                raw[f][idx, j] = values[keep]

            sym_actions = actions.get(symbol)
            if sym_actions is None or sym_actions.is_empty():
                continue
            found, skipped = adjustment_events(dates, frame["close"].to_list(), sym_actions)
            notes += [PanelNote(symbol, _note_text(n_)) for n_ in skipped]
            for ev in found:
                at = bisect.bisect_left(days, ev.ex_date)
                if at >= n:
                    continue
                if at == 0 and days[0] > ev.ex_date:
                    continue  # before the panel: already reflected in the raw prices
                events.setdefault(at, []).append(PanelEvent(symbol, ev))
                price_factor[at:, j] *= ev.price_factor
                volume_factor[at:, j] *= ev.volume_factor

        base: dict[Field, FloatArray] = {f: raw[f] / price_factor for f in PRICE_FIELDS}
        base["volume"] = raw["volume"] / volume_factor
        for array in (*raw.values(), *base.values(), price_factor, volume_factor):
            _read_only(array)
        return cls(
            sessions=days,
            symbols=symbols,
            raw=raw,
            base=base,
            price_factor=price_factor,
            volume_factor=volume_factor,
            events={i: tuple(evs) for i, evs in events.items()},
            notes=tuple(notes),
            _session_index=index,
            _symbol_index={s: j for j, s in enumerate(symbols)},
        )

    def __getstate__(self) -> dict[str, Any]:
        """Pickle the data only: cached subsets are copies that can be rebuilt."""
        state = {f.name: getattr(self, f.name) for f in fields(self)}
        state["_subsets"] = {}
        return state

    def __setstate__(self, state: dict[str, Any]) -> None:
        for name, value in state.items():
            object.__setattr__(self, name, value)
        # numpy does not keep the read-only flag through a pickle
        for array in (*self.raw.values(), *self.base.values()):
            _read_only(array)
        _read_only(self.price_factor)
        _read_only(self.volume_factor)

    def __len__(self) -> int:
        return len(self.sessions)

    def session_index(self, day: dt.date) -> int:
        return self._session_index[day]

    def symbol_index(self, symbol: str) -> int:
        try:
            return self._symbol_index[symbol]
        except KeyError:
            raise KeyError(f"{symbol} is not in this panel") from None

    def subset(self, symbols: Sequence[str]) -> MarketPanel:
        """The same sessions restricted to ``symbols`` (in that order).

        The last :data:`MAX_SUBSETS` used are cached: each one is a copy of the data.

        A sleeve of a composite run sees only its own universe: its "equal weight
        across symbols" or "1/N slots" must not count the other sleeves' symbols.
        """
        key = tuple(symbols)
        if key == self.symbols:
            return self
        # pop with a default everywhere: threads sharing a panel must not raise
        cached = self._subsets.pop(key, None)
        if cached is not None:
            self._subsets[key] = cached  # back to the end: most recently used
            return cached
        cols = [self.symbol_index(s) for s in key]
        wanted = set(key)

        def pick(array: FloatArray) -> FloatArray:
            return _read_only(np.ascontiguousarray(array[:, cols]))

        events = {
            i: kept
            for i, evs in self.events.items()
            if (kept := tuple(e for e in evs if e.symbol in wanted))
        }
        panel = MarketPanel(
            sessions=self.sessions,
            symbols=key,
            raw={f: pick(a) for f, a in self.raw.items()},
            base={f: pick(a) for f, a in self.base.items()},
            price_factor=pick(self.price_factor),
            volume_factor=pick(self.volume_factor),
            events=events,
            notes=tuple(n for n in self.notes if n.symbol in wanted),
            _session_index=self._session_index,
            _symbol_index={s: j for j, s in enumerate(key)},
        )
        self._subsets[key] = panel
        for oldest in list(self._subsets)[:-MAX_SUBSETS]:
            self._subsets.pop(oldest, None)
        return panel

    def starting_at(self, index: int) -> MarketPanel:
        """The panel as if its history began on session ``index``.

        Configurations with different warm-ups share one loaded panel, but some
        rules read all the history they can see (a GARCH fit, for one), so each
        must see exactly the history a run of its own would have loaded.

        The arrays are bitwise those of :meth:`from_frames` on ``sessions[index:]``.
        Adjustment factors restart at one and replay the kept events, because
        dividing by the factor at the cut would round differently.
        """
        if index == 0:
            return self
        if not 0 < index < len(self.sessions):
            raise IndexError(f"session index {index} outside the panel")
        days = self.sessions[index:]
        raw = {f: a[index:] for f, a in self.raw.items()}
        price_factor = np.ones((len(days), len(self.symbols)))
        volume_factor = np.ones((len(days), len(self.symbols)))
        events: dict[int, tuple[PanelEvent, ...]] = {}
        for i in sorted(i for i in self.events if i >= index):
            at = i - index
            # An ex-date before the first session is already in that session's raw price.
            kept = tuple(e for e in self.events[i] if at > 0 or e.event.ex_date >= days[0])
            if not kept:
                continue
            events[at] = kept
            for item in kept:
                j = self._symbol_index[item.symbol]
                price_factor[at:, j] *= item.event.price_factor
                volume_factor[at:, j] *= item.event.volume_factor
        base: dict[Field, FloatArray] = {f: raw[f] / price_factor for f in PRICE_FIELDS}
        base["volume"] = raw["volume"] / volume_factor
        for array in (*raw.values(), *base.values(), price_factor, volume_factor):
            _read_only(array)
        return MarketPanel(
            sessions=days,
            symbols=self.symbols,
            raw=raw,
            base=base,
            price_factor=price_factor,
            volume_factor=volume_factor,
            events=events,
            notes=self.notes,
            _session_index={d: i for i, d in enumerate(days)},
            _symbol_index=self._symbol_index,
        )

    def view(self, index: int) -> DataView:
        """The world as seen after the close of session ``index``."""
        if not 0 <= index < len(self.sessions):
            raise IndexError(f"session index {index} outside the panel")
        return DataView(self, index)

    def adjusted_as_of(self, field: Field, index: int) -> FloatArray:
        """Every session's ``field`` adjusted as seen on session ``index`` (all symbols).

        Rows after ``index`` are included: this is for the engine's fill and
        mark prices on the adjusted basis, never for strategies.
        """
        factor = self.volume_factor if field == "volume" else self.price_factor
        return _read_only(self.base[field] * factor[index])


def _note_text(note: AdjustmentNote) -> str:
    return f"{note.type} on {note.ex_date} ({note.value:g}) not applied: {note.reason}"


class DataView:
    """Read-only market data up to and including ``as_of``.

    Every accessor takes ``adjusted``: ``True`` (the default) returns
    point-in-time adjusted prices, the right input for signals because
    dividends and splits do not create fake returns. ``False`` returns the raw
    prices that traded. Arrays are read-only and end at ``as_of``.
    """

    __slots__ = ("_index", "_panel")

    def __init__(self, panel: MarketPanel, index: int) -> None:
        self._panel = panel
        self._index = index

    @property
    def as_of(self) -> dt.date:
        return self._panel.sessions[self._index]

    @property
    def symbols(self) -> tuple[str, ...]:
        return self._panel.symbols

    def sessions(self, lookback: int | None = None) -> tuple[dt.date, ...]:
        """Session dates up to ``as_of`` (the last ``lookback`` of them if given)."""
        start = 0 if lookback is None else max(0, self._index + 1 - lookback)
        return self._panel.sessions[start : self._index + 1]

    def history(
        self,
        symbol: str,
        field: Field = "close",
        lookback: int | None = None,
        *,
        adjusted: bool = True,
        end: dt.date | None = None,
    ) -> FloatArray:
        """Values of ``field`` up to ``end`` (default ``as_of``), oldest first.

        ``lookback`` limits the result to the last that many sessions; fewer are
        returned near the start of the data. Missing bars are NaN.
        """
        stop = self._resolve(end)
        if lookback is not None and lookback < 1:
            raise ValueError("lookback must be at least 1")
        start = 0 if lookback is None else max(0, stop + 1 - lookback)
        j = self._panel.symbol_index(symbol)
        if not adjusted:
            return self._panel.raw[field][start : stop + 1, j]
        factor = self._panel.volume_factor if field == "volume" else self._panel.price_factor
        return _read_only(self._panel.base[field][start : stop + 1, j] * factor[self._index, j])

    def matrix(
        self,
        field: Field = "close",
        lookback: int | None = None,
        *,
        adjusted: bool = True,
        symbols: Sequence[str] | None = None,
    ) -> FloatArray:
        """``field`` for every symbol up to ``as_of``: rows are sessions (oldest first),
        columns follow :attr:`symbols`. Lets a strategy compute across symbols at once.

        With ``symbols``, the columns are those symbols in that order. Use it for a
        symbol set that changes over time (holdings); :meth:`select` is for a fixed
        universe, as it keeps a copy of the data per set.
        """
        if lookback is not None and lookback < 1:
            raise ValueError("lookback must be at least 1")
        stop = self._index
        start = 0 if lookback is None else max(0, stop + 1 - lookback)
        rows = slice(start, stop + 1)
        factor = self._panel.volume_factor if field == "volume" else self._panel.price_factor
        if symbols is None:
            if not adjusted:
                return self._panel.raw[field][rows]
            return _read_only(self._panel.base[field][rows] * factor[self._index])
        cols = np.array([self._panel.symbol_index(s) for s in symbols], dtype=np.intp)
        # np.take keeps the result C-contiguous, as after select(). ``array[:, cols]``
        # would not, and another memory layout changes BLAS rounding in the results.
        if not adjusted:
            return _read_only(np.take(self._panel.raw[field][rows], cols, axis=1))
        values = np.take(self._panel.base[field][rows], cols, axis=1)
        return _read_only(values * factor[self._index, cols])

    def latest(self, symbol: str, field: Field = "close", *, adjusted: bool = True) -> float:
        """The value of ``field`` on ``as_of`` (NaN if the symbol has no bar that day)."""
        return float(self.history(symbol, field, 1, adjusted=adjusted)[-1])

    def at(
        self, symbol: str, day: dt.date, field: Field = "close", *, adjusted: bool = True
    ) -> float:
        """The value of ``field`` on ``day``; raises :class:`LookAheadError` after ``as_of``."""
        return float(self.history(symbol, field, 1, adjusted=adjusted, end=day)[-1])

    def select(self, symbols: Sequence[str]) -> DataView:
        """The same moment in time, restricted to ``symbols``."""
        return DataView(self._panel.subset(symbols), self._index)

    def has_bar(self, symbol: str) -> bool:
        return math.isfinite(self.latest(symbol, adjusted=False))

    def _resolve(self, end: dt.date | None) -> int:
        if end is None:
            return self._index
        if end > self.as_of:
            raise LookAheadError(f"read of {end} after as_of {self.as_of}")
        try:
            return self._panel.session_index(end)
        except KeyError:
            raise KeyError(f"{end} is not a session of this panel") from None

    def __repr__(self) -> str:
        return f"DataView(as_of={self.as_of}, symbols={len(self.symbols)})"
