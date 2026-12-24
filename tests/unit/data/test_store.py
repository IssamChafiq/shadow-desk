from __future__ import annotations

import datetime as dt
import os
from pathlib import Path

import polars as pl
import pytest

from _support.market import make_actions, make_bars, utc
from shadowdesk.data import store as store_module
from shadowdesk.data.schema import BAR_SCHEMA, PriceBasis, conform
from shadowdesk.data.store import MarketDataStore
from shadowdesk.data.symbols import InvalidSymbolError

D = dt.date


INGESTED = utc(2024, 4, 1)


def stored(bars: pl.DataFrame, ingested: dt.datetime = INGESTED) -> pl.DataFrame:
    return conform(
        bars.with_columns(
            pl.lit("USD").alias("currency"),
            pl.lit("XNYS").alias("exchange"),
            pl.lit(ingested).cast(pl.Datetime("us", "UTC")).alias("ingested_at"),
        ),
        BAR_SCHEMA,
    )


@pytest.fixture
def store(tmp_path: Path) -> MarketDataStore:
    return MarketDataStore(tmp_path / "data", ["fakeprov", "other"])


def test_round_trip_and_layout(store: MarketDataStore) -> None:
    bars = stored(make_bars(D(2024, 1, 2), D(2024, 1, 31)))
    store.write_bars("fakeprov", "FAKEA", bars)
    path = store.root / "bars" / "provider=fakeprov" / "symbol=FAKEA" / "bars.parquet"
    assert path.is_file()
    assert store.read_raw_bars("FAKEA", "fakeprov").equals(bars)
    assert not list(path.parent.glob("*.tmp"))  # atomic write left nothing behind
    actions = make_actions([(D(2024, 1, 10), "dividend", 0.5)])
    store.write_actions("FAKEA", actions)
    assert store.read_actions("FAKEA").equals(actions)


def test_missing_series_are_empty(store: MarketDataStore) -> None:
    assert store.read_raw_bars("FAKEA", "fakeprov").is_empty()
    assert store.read_actions("FAKEA").is_empty()
    assert store.coverage() == []
    assert store.latest_session() is None
    with pytest.raises(KeyError):
        store.get_bars("FAKEA")


@pytest.mark.parametrize("bad", ["../etc", "a/b", "SP Y", "", "x" * 30])
def test_symbols_cannot_escape_the_store(store: MarketDataStore, bad: str) -> None:
    with pytest.raises(InvalidSymbolError):
        store.bars_path("fakeprov", bad)


def test_coverage_and_latest_session_via_duckdb(store: MarketDataStore) -> None:
    store.write_bars("fakeprov", "FAKEA", stored(make_bars(D(2024, 1, 2), D(2024, 1, 31))))
    store.write_bars("other", "FAKEB", stored(make_bars(D(2024, 2, 1), D(2024, 2, 29))))
    rows = store.coverage()
    assert [(r.symbol, r.provider, r.first_date, r.last_date, r.bars) for r in rows] == [
        ("FAKEA", "fakeprov", D(2024, 1, 2), D(2024, 1, 31), 21),
        ("FAKEB", "other", D(2024, 2, 1), D(2024, 2, 29), 20),
    ]
    assert rows[0].last_ingested_at == utc(2024, 4, 1)  # comes back in UTC
    assert store.latest_session() == D(2024, 2, 29)


def test_provider_preference(store: MarketDataStore) -> None:
    store.write_bars("other", "FAKEA", stored(make_bars(D(2024, 1, 2), D(2024, 1, 5))))
    assert store.primary_provider("FAKEA") == "other"
    store.write_bars("fakeprov", "FAKEA", stored(make_bars(D(2024, 1, 2), D(2024, 1, 5))))
    assert store.stored_providers("FAKEA") == ["fakeprov", "other"]


def test_query_bars_range(store: MarketDataStore) -> None:
    store.write_bars("fakeprov", "FAKEA", stored(make_bars(D(2024, 1, 2), D(2024, 1, 31))))
    window = store.query_bars("FAKEA", "fakeprov", D(2024, 1, 10), D(2024, 1, 12))
    assert window["session_date"].to_list() == [D(2024, 1, 10), D(2024, 1, 11), D(2024, 1, 12)]
    assert store.query_bars("FAKEA", "fakeprov", None, None).height == 21


def test_price_bases(store: MarketDataStore) -> None:
    store.write_bars("fakeprov", "FAKEA", stored(make_bars(D(2024, 1, 2), D(2024, 1, 31))))
    store.write_actions("FAKEA", make_actions([(D(2024, 1, 16), "dividend", 1.0)]))
    raw = store.get_bars("FAKEA", basis=PriceBasis.RAW_WITH_ACTIONS)
    adj = store.get_bars("FAKEA", basis=PriceBasis.ADJUSTED)
    assert raw.actions.height == 1
    before = pl.col("session_date") < D(2024, 1, 16)
    assert (adj.bars.filter(before)["close"] < raw.bars.filter(before)["close"]).all()
    assert adj.bars["close"][-1] == raw.bars["close"][-1]
    # Ending before the ex-date: the dividend is not knowable yet, nothing is rescaled.
    early = store.get_bars("FAKEA", end=D(2024, 1, 12), basis=PriceBasis.ADJUSTED)
    assert (
        early.bars["close"].to_list()
        == raw.bars.filter(pl.col("session_date") <= D(2024, 1, 12))["close"].to_list()
    )
    windowed = store.get_bars("FAKEA", start=D(2024, 1, 20), basis=PriceBasis.RAW_WITH_ACTIONS)
    assert windowed.actions.is_empty() and windowed.bars["session_date"][0] == D(2024, 1, 22)


def test_content_hash_ignores_ingest_time_but_not_values(store: MarketDataStore) -> None:
    bars = make_bars(D(2024, 1, 2), D(2024, 1, 31))
    store.write_bars("fakeprov", "FAKEA", stored(bars, utc(2024, 4, 1)))
    first = store.content_hash("FAKEA", "fakeprov")
    store.write_bars("fakeprov", "FAKEA", stored(bars, utc(2025, 1, 1)))
    assert store.content_hash("FAKEA", "fakeprov") == first
    store.write_actions("FAKEA", make_actions([(D(2024, 1, 16), "dividend", 1.0)]))
    with_div = store.content_hash("FAKEA", "fakeprov")
    assert with_div != first
    revised = bars.with_columns(pl.col("close") * 1.0000001)
    store.write_bars("fakeprov", "FAKEA", stored(revised))
    assert store.content_hash("FAKEA", "fakeprov") != with_div
    assert len(first) == 64


def test_snapshot_hash(store: MarketDataStore) -> None:
    store.write_bars("fakeprov", "FAKEA", stored(make_bars(D(2024, 1, 2), D(2024, 1, 31))))
    store.write_bars("fakeprov", "FAKEB", stored(make_bars(D(2024, 1, 2), D(2024, 1, 31), base=50)))
    h = store.snapshot_hash(["FAKEA", "FAKEB"], D(2024, 1, 2), D(2024, 1, 15))
    assert h == store.snapshot_hash(["fakeb", "FAKEA", "FAKEA"], D(2024, 1, 2), D(2024, 1, 15))
    assert h != store.snapshot_hash(["FAKEA", "FAKEB"], D(2024, 1, 2), D(2024, 1, 16))
    # Data after the window does not change the snapshot of the window.
    store.write_bars("fakeprov", "FAKEA", stored(make_bars(D(2024, 1, 2), D(2024, 2, 29))))
    assert h == store.snapshot_hash(["FAKEA", "FAKEB"], D(2024, 1, 2), D(2024, 1, 15))
    assert h != store.snapshot_hash(["FAKEA", "FAKEB", "FAKEC"], D(2024, 1, 2), D(2024, 1, 15))


def test_atomic_write_waits_out_a_short_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = os.replace
    calls = [0]

    def locked_twice(src: Path, dst: Path) -> None:
        calls[0] += 1
        if calls[0] <= 2:
            raise PermissionError(13, "locked")
        real(src, dst)

    monkeypatch.setattr(store_module, "_REPLACE_WAIT_SECONDS", 0)
    monkeypatch.setattr(os, "replace", locked_twice)
    target = tmp_path / "report.json"
    store_module.atomic_write_text("new", target)
    assert target.read_text(encoding="utf-8") == "new"
    assert calls[0] == 3


def test_atomic_write_raises_on_a_lasting_lock_and_keeps_the_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def locked(src: Path, dst: Path) -> None:
        raise PermissionError(13, "locked")

    target = tmp_path / "report.json"
    target.write_text("old", encoding="utf-8")
    monkeypatch.setattr(store_module, "_REPLACE_WAIT_SECONDS", 0)
    monkeypatch.setattr(os, "replace", locked)
    with pytest.raises(PermissionError):
        store_module.atomic_write_text("new", target)
    assert target.read_text(encoding="utf-8") == "old"
    assert list(tmp_path.iterdir()) == [target]
