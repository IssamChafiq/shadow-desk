"""Parquet market-data store queried through DuckDB.

Layout under ``var/data`` (git-ignored, never committed)::

    bars/provider=<p>/symbol=<SYM>/bars.parquet     raw daily OHLCV
    actions/symbol=<SYM>/actions.parquet            dividends and splits
    quality/symbol=<SYM>/report.json                latest quality report

Writes are atomic: a temp file is written, then renamed over the target, so a
reader never sees half a file. Price bases are computed on read (``adjusted``)
or returned as stored with their actions (``raw_with_actions``).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import os
import time
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import duckdb
import polars as pl

from shadowdesk.data.adjust import AdjustmentNote, back_adjust
from shadowdesk.data.schema import (
    ACTION_SCHEMA,
    BAR_SCHEMA,
    PriceBasis,
    conform,
    empty_actions,
)
from shadowdesk.data.symbols import normalize_symbol

_HIVE_TYPES = "{'provider': 'VARCHAR', 'symbol': 'VARCHAR'}"

_REPLACE_ATTEMPTS = 20
_REPLACE_WAIT_SECONDS = 0.05


@dataclass(frozen=True, slots=True)
class CoverageRow:
    symbol: str
    provider: str
    first_date: dt.date
    last_date: dt.date
    bars: int
    last_ingested_at: dt.datetime


@dataclass(frozen=True, slots=True)
class BarsResult:
    """Bars for one symbol on one price basis, with what was done to them."""

    symbol: str
    provider: str
    basis: PriceBasis
    bars: pl.DataFrame
    actions: pl.DataFrame
    notes: list[AdjustmentNote] = field(default_factory=list)


def _replace(tmp: Path, path: Path) -> None:
    """Rename ``tmp`` over ``path``, waiting out a short lock on the target.

    Windows refuses the rename while another thread or process reads or replaces the
    same file. That clears in milliseconds, so retry for about a second, then raise.
    """
    for attempt in range(1, _REPLACE_ATTEMPTS + 1):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS:
                raise
            time.sleep(_REPLACE_WAIT_SECONDS)


def _atomic_write_parquet(df: pl.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        df.write_parquet(tmp, compression="zstd", statistics=True)
        _replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def atomic_write_text(text: str, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8", newline="\n")
        _replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    # Timestamps are stored in UTC and must come back in UTC, whatever the machine's zone.
    con.execute("SET TimeZone = 'UTC'")
    return con


def _glob(path: Path) -> str:
    return path.as_posix()


class MarketDataStore:
    """File-backed store for raw bars, corporate actions and quality reports."""

    def __init__(self, data_dir: Path, provider_order: Sequence[str]) -> None:
        self.root = data_dir
        self.provider_order = list(provider_order)
        self._hash_cache: dict[tuple[object, ...], str] = {}

    # ---------------------------------------------------------------- paths

    def bars_path(self, provider: str, symbol: str) -> Path:
        return (
            self.root
            / "bars"
            / f"provider={provider}"
            / f"symbol={normalize_symbol(symbol)}"
            / "bars.parquet"
        )

    def actions_path(self, symbol: str) -> Path:
        return self.root / "actions" / f"symbol={normalize_symbol(symbol)}" / "actions.parquet"

    def quality_path(self, symbol: str) -> Path:
        return self.root / "quality" / f"symbol={normalize_symbol(symbol)}" / "report.json"

    # ---------------------------------------------------------------- raw access

    def stored_providers(self, symbol: str) -> list[str]:
        """Providers holding bars for ``symbol``, in configured preference order."""
        sym = normalize_symbol(symbol)
        base = self.root / "bars"
        found = [
            p.parent.name.removeprefix("provider=")
            for p in base.glob(f"provider=*/symbol={sym}")
            if (p / "bars.parquet").is_file()
        ]
        rank = {name: i for i, name in enumerate(self.provider_order)}
        return sorted(found, key=lambda name: (rank.get(name, len(rank)), name))

    def primary_provider(self, symbol: str) -> str | None:
        providers = self.stored_providers(symbol)
        return providers[0] if providers else None

    def read_raw_bars(self, symbol: str, provider: str) -> pl.DataFrame:
        path = self.bars_path(provider, symbol)
        if not path.is_file():
            return pl.DataFrame(schema=BAR_SCHEMA)
        return conform(pl.read_parquet(path), BAR_SCHEMA).sort("session_date")

    def write_bars(self, provider: str, symbol: str, bars: pl.DataFrame) -> None:
        df = conform(bars, BAR_SCHEMA).sort("session_date")
        _atomic_write_parquet(df, self.bars_path(provider, symbol))

    def read_actions(self, symbol: str) -> pl.DataFrame:
        path = self.actions_path(symbol)
        if not path.is_file():
            return empty_actions()
        return conform(pl.read_parquet(path), ACTION_SCHEMA).sort("ex_date", "type")

    def write_actions(self, symbol: str, actions: pl.DataFrame) -> None:
        df = conform(actions, ACTION_SCHEMA).sort("ex_date", "type")
        _atomic_write_parquet(df, self.actions_path(symbol))

    # ---------------------------------------------------------------- queries (DuckDB)

    def _bar_files_glob(self) -> str | None:
        base = self.root / "bars"
        if not any(base.glob("provider=*/symbol=*/bars.parquet")):
            return None
        return _glob(base) + "/provider=*/symbol=*/bars.parquet"

    def coverage(self) -> list[CoverageRow]:
        """First and last session, bar count and last ingest time for every stored series."""
        pattern = self._bar_files_glob()
        if pattern is None:
            return []
        with _connect() as con:
            rows = con.execute(
                f"""
                SELECT symbol, provider, min(session_date), max(session_date),
                       count(*), max(ingested_at)
                FROM read_parquet($pattern, hive_partitioning = true, hive_types = {_HIVE_TYPES})
                GROUP BY ALL
                ORDER BY symbol, provider
                """,  # noqa: S608 - _HIVE_TYPES is a constant; values are bound parameters
                {"pattern": pattern},
            ).fetchall()
        return [CoverageRow(*row) for row in rows]

    def latest_session(self) -> dt.date | None:
        """Most recent session date present anywhere in the store."""
        pattern = self._bar_files_glob()
        if pattern is None:
            return None
        with _connect() as con:
            row = con.execute(
                "SELECT max(session_date) FROM read_parquet($pattern)", {"pattern": pattern}
            ).fetchone()
        value = row[0] if row else None
        return value if isinstance(value, dt.date) else None

    def query_bars(
        self, symbol: str, provider: str, start: dt.date | None, end: dt.date | None
    ) -> pl.DataFrame:
        """Raw bars in ``[start, end]`` (inclusive, either bound optional).

        One file is read directly with Polars: opening a DuckDB connection costs
        more than the read itself. DuckDB serves the cross-file queries.
        """
        path = self.bars_path(provider, symbol)
        if not path.is_file():
            return pl.DataFrame(schema=BAR_SCHEMA)
        frame = pl.scan_parquet(path)
        if start is not None:
            frame = frame.filter(pl.col("session_date") >= start)
        if end is not None:
            frame = frame.filter(pl.col("session_date") <= end)
        return conform(frame.sort("session_date").collect(), BAR_SCHEMA)

    # ---------------------------------------------------------------- price bases

    def get_bars(
        self,
        symbol: str,
        *,
        start: dt.date | None = None,
        end: dt.date | None = None,
        basis: PriceBasis = PriceBasis.ADJUSTED,
        provider: str | None = None,
    ) -> BarsResult:
        """Bars for ``symbol`` on the requested price basis.

        ``adjusted`` is computed from the stored raw bars and actions, using
        only actions up to ``end``. The result is therefore what an observer
        standing at ``end`` would have computed, so nothing leaks backwards
        from later dividends. ``raw_with_actions`` returns raw bars plus the
        actions inside the window.
        """
        sym = normalize_symbol(symbol)
        chosen = provider or self.primary_provider(sym)
        if chosen is None:
            raise KeyError(f"no stored bars for {sym}")
        raw = self.query_bars(sym, chosen, None, end)
        actions = self.read_actions(sym)
        if end is not None:
            actions = actions.filter(pl.col("ex_date") <= end)

        notes: list[AdjustmentNote] = []
        if basis is PriceBasis.ADJUSTED:
            bars, notes = back_adjust(raw, actions)
        else:
            bars = raw
        if start is not None:
            bars = bars.filter(pl.col("session_date") >= start)
            actions = actions.filter(pl.col("ex_date") >= start)
            notes = [n for n in notes if n.ex_date >= start]
        return BarsResult(sym, chosen, basis, bars, actions, notes)

    # ---------------------------------------------------------------- hashing

    def content_hash(
        self,
        symbol: str,
        provider: str,
        start: dt.date | None = None,
        end: dt.date | None = None,
    ) -> str:
        """SHA-256 of the bars and actions of one series over a date range.

        The hash covers values only (dates, OHLCV, actions), never ``ingested_at``.
        Re-ingesting identical data therefore keeps the same hash, while any revised
        price or added dividend changes it.
        """
        sym = normalize_symbol(symbol)
        key = (
            sym,
            provider,
            start,
            end,
            _stamp(self.bars_path(provider, sym)),
            _stamp(self.actions_path(sym)),
        )
        cached = self._hash_cache.get(key)
        if cached is not None:
            return cached
        bars = self.query_bars(symbol, provider, start, end)
        actions = self.read_actions(symbol)
        if start is not None:
            actions = actions.filter(pl.col("ex_date") >= start)
        if end is not None:
            actions = actions.filter(pl.col("ex_date") <= end)
        digest = hashlib.sha256()
        digest.update(f"{normalize_symbol(symbol)}|{provider}\n".encode())
        for row in bars.select(
            "session_date", "open", "high", "low", "close", "volume"
        ).iter_rows():
            digest.update(_canonical(row))
        digest.update(b"--actions--\n")
        for row in actions.select("ex_date", "type", "value").iter_rows():
            digest.update(_canonical(row))
        value = digest.hexdigest()
        if len(self._hash_cache) > 4096:
            self._hash_cache.clear()
        self._hash_cache[key] = value
        return value

    def snapshot_hash(
        self, symbols: Iterable[str], start: dt.date | None, end: dt.date | None
    ) -> str:
        """Hash of every series a run reads.

        Stored on each run. If the same config is re-run later and the hash
        differs, the data changed underneath it and the UI must say so.
        """
        digest = hashlib.sha256()
        for sym in sorted({normalize_symbol(s) for s in symbols}):
            provider = self.primary_provider(sym)
            part = self.content_hash(sym, provider, start, end) if provider else "missing"
            digest.update(f"{sym}={provider}:{part}\n".encode())
        return digest.hexdigest()


def _stamp(path: Path) -> tuple[int, int] | None:
    """File identity for caching: files are replaced atomically, so this changes on write."""
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return stat.st_mtime_ns, stat.st_size


def _canonical(row: tuple[object, ...]) -> bytes:
    """Stable text form of a row: ``repr`` of a float is its shortest exact round-trip."""
    parts = []
    for value in row:
        if isinstance(value, float):
            parts.append(repr(value))
        elif isinstance(value, dt.date):
            parts.append(value.isoformat())
        else:
            parts.append("" if value is None else str(value))
    return ("|".join(parts) + "\n").encode()
