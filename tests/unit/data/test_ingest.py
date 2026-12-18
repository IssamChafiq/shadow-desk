"""Ingestion rules: completed sessions only, incremental, revisions, explicit fallback."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import polars as pl
import pytest

from _support.market import Clock, FakeProvider, make_actions, make_bars, utc
from shadowdesk.data.ingest import Ingestor, IngestStatus
from shadowdesk.data.providers.base import ProviderUnavailableError, TransientProviderError
from shadowdesk.data.quality import CheckStatus, QualityRepository
from shadowdesk.data.store import MarketDataStore
from shadowdesk.settings import DataSettings

D = dt.date
HISTORY = make_bars(D(2024, 1, 2), D(2024, 3, 28))


@pytest.fixture
def store(tmp_path: Path) -> MarketDataStore:
    return MarketDataStore(tmp_path / "data", ["fakeprov", "backup"])


def make_ingestor(store: MarketDataStore, providers: list[FakeProvider], clock: Clock) -> Ingestor:
    return Ingestor(
        store=store,
        quality=QualityRepository(store.quality_path, store.root / "quality"),
        providers=providers,
        settings=DataSettings(history_start=D(2020, 1, 2), overlap_sessions=3),
        clock=clock,
    )


def test_full_ingest_stores_only_completed_sessions(store: MarketDataStore) -> None:
    provider = FakeProvider(bars={"FAKEA": HISTORY})
    # 2024-03-15 at 15:00 UTC: the market is open, today's bar is not final yet.
    outcome = make_ingestor(store, [provider], Clock(utc(2024, 3, 15, 15))).refresh_symbol("fakea")
    assert outcome.status is IngestStatus.UPDATED and outcome.full
    assert outcome.last_date == D(2024, 3, 14)
    assert provider.bar_calls() == [("FAKEA", D(2020, 1, 2), D(2024, 3, 14))]
    stored = store.read_raw_bars("FAKEA", "fakeprov")
    assert stored["session_date"].max() == D(2024, 3, 14)
    assert set(stored["currency"].to_list()) == {"USD"}
    assert set(stored["exchange"].to_list()) == {"XNYS"}
    report = QualityRepository(store.quality_path, store.root / "quality").load("FAKEA")
    assert report is not None and report.status is CheckStatus.OK
    assert outcome.quality is CheckStatus.OK


def test_incremental_update_fetches_overlap_and_appends(store: MarketDataStore) -> None:
    provider = FakeProvider(bars={"FAKEA": HISTORY})
    clock = Clock(utc(2024, 3, 13, 22))
    ingestor = make_ingestor(store, [provider], clock)
    ingestor.refresh_symbol("FAKEA")
    first_ingest = store.read_raw_bars("FAKEA", "fakeprov")["ingested_at"][0]

    clock.now = utc(2024, 3, 15, 22)
    outcome = ingestor.refresh_symbol("FAKEA")
    assert outcome.status is IngestStatus.UPDATED and not outcome.full
    assert outcome.new_bars == 2
    # Overlap of 3 sessions before the last stored bar (2024-03-13).
    assert provider.bar_calls()[-1] == ("FAKEA", D(2024, 3, 8), D(2024, 3, 15))
    stored = store.read_raw_bars("FAKEA", "fakeprov")
    assert stored["session_date"].max() == D(2024, 3, 15)
    assert stored["ingested_at"][0] == first_ingest  # old rows untouched
    assert stored["ingested_at"][-1] == utc(2024, 3, 15, 22)


def test_up_to_date_does_not_fetch(store: MarketDataStore) -> None:
    provider = FakeProvider(bars={"FAKEA": HISTORY})
    ingestor = make_ingestor(store, [provider], Clock(utc(2024, 3, 13, 22)))
    ingestor.refresh_symbol("FAKEA")
    calls = len(provider.calls)
    outcome = ingestor.refresh_symbol("FAKEA")
    assert outcome.status is IngestStatus.UP_TO_DATE and outcome.new_bars == 0
    assert len(provider.calls) == calls


def test_price_revision_triggers_logged_full_reingest(store: MarketDataStore) -> None:
    provider = FakeProvider(bars={"FAKEA": HISTORY})
    clock = Clock(utc(2024, 3, 13, 22))
    ingestor = make_ingestor(store, [provider], clock)
    ingestor.refresh_symbol("FAKEA")
    provider.bars["FAKEA"] = HISTORY.with_columns(pl.col("close") * 1.01)
    clock.now = utc(2024, 3, 15, 22)
    outcome = ingestor.refresh_symbol("FAKEA")
    assert outcome.full
    assert any("full re-ingest" in m and "close" in m for m in outcome.messages)
    stored = store.read_raw_bars("FAKEA", "fakeprov")
    assert stored["close"].to_list() == pytest.approx(
        HISTORY.filter(pl.col("session_date") <= D(2024, 3, 15))["close"] * 1.01
    )
    assert stored["ingested_at"].unique().to_list() == [utc(2024, 3, 15, 22)]


def test_volume_revision_updates_overlap_rows_and_says_so(store: MarketDataStore) -> None:
    provider = FakeProvider(bars={"FAKEA": HISTORY})
    clock = Clock(utc(2024, 3, 13, 22))
    ingestor = make_ingestor(store, [provider], clock)
    ingestor.refresh_symbol("FAKEA")
    provider.bars["FAKEA"] = HISTORY.with_columns(
        pl.when(pl.col("session_date") == D(2024, 3, 13))
        .then(pl.lit(2_000_000, dtype=pl.Int64))
        .otherwise(pl.col("volume"))
        .alias("volume")
    )
    clock.now = utc(2024, 3, 14, 22)
    outcome = ingestor.refresh_symbol("FAKEA")
    assert not outcome.full and outcome.new_bars == 1
    assert any("revised the volume of 1" in m for m in outcome.messages)
    stored = store.read_raw_bars("FAKEA", "fakeprov")
    assert stored.filter(pl.col("session_date") == D(2024, 3, 13))["volume"][0] == 2_000_000


def test_new_past_dividend_is_a_revision(store: MarketDataStore) -> None:
    provider = FakeProvider(bars={"FAKEA": HISTORY})
    clock = Clock(utc(2024, 3, 13, 22))
    ingestor = make_ingestor(store, [provider], clock)
    ingestor.refresh_symbol("FAKEA")
    provider.actions["FAKEA"] = make_actions([(D(2024, 3, 12), "dividend", 0.5)])
    clock.now = utc(2024, 3, 14, 22)
    outcome = ingestor.refresh_symbol("FAKEA")
    assert outcome.full
    assert store.read_actions("FAKEA").height == 1


def test_new_dividend_after_last_bar_is_appended(store: MarketDataStore) -> None:
    provider = FakeProvider(bars={"FAKEA": HISTORY})
    clock = Clock(utc(2024, 3, 13, 22))
    ingestor = make_ingestor(store, [provider], clock)
    ingestor.refresh_symbol("FAKEA")
    provider.actions["FAKEA"] = make_actions([(D(2024, 3, 14), "dividend", 0.5)])
    clock.now = utc(2024, 3, 14, 22)
    outcome = ingestor.refresh_symbol("FAKEA")
    assert not outcome.full
    assert store.read_actions("FAKEA").rows() == [(D(2024, 3, 14), "dividend", 0.5)]


def test_fallback_is_explicit_and_keeps_actions(store: MarketDataStore) -> None:
    primary = FakeProvider(fail_with=TransientProviderError("fakeprov", "FAKEA", "timeout"))
    backup = FakeProvider(name="stooq", bars={"FAKEA": HISTORY})
    store.write_actions("FAKEA", make_actions([(D(2024, 1, 10), "dividend", 0.1)]))
    outcome = make_ingestor(store, [primary, backup], Clock(utc(2024, 3, 13, 22))).refresh_symbol(
        "FAKEA"
    )
    assert outcome.status is IngestStatus.UPDATED
    assert outcome.provider == "stooq" and outcome.fallback_from == "fakeprov"
    assert "fallback stooq" in outcome.messages[0]
    assert outcome.messages[0].startswith("fakeprov: timeout;")
    assert store.read_actions("FAKEA").height == 1  # a provider without actions overwrites nothing
    assert outcome.quality is CheckStatus.WARN  # provider_limits warning


def test_all_providers_failing_is_reported(store: MarketDataStore) -> None:
    a = FakeProvider(fail_with=TransientProviderError("fakeprov", "FAKEA", "timeout"))
    b = FakeProvider(name="stooq", fail_with=ProviderUnavailableError("stooq", "FAKEA", "blocked"))
    outcome = make_ingestor(store, [a, b], Clock(utc(2024, 3, 13, 22))).refresh_symbol("FAKEA")
    assert outcome.status is IngestStatus.FAILED
    assert outcome.error == "fakeprov: timeout; stooq: blocked"
    assert store.read_raw_bars("FAKEA", "fakeprov").is_empty()


def test_refresh_many_reports_progress_and_stops(store: MarketDataStore) -> None:
    provider = FakeProvider(bars={"FAKEA": HISTORY, "FAKEB": HISTORY})
    ingestor = make_ingestor(store, [provider], Clock(utc(2024, 3, 13, 22)))
    seen: list[tuple[int, int, str]] = []
    outcomes = ingestor.refresh_many(
        ["FAKEA", "FAKEB", "FAKEC"],
        on_progress=lambda d, t, o: seen.append((d, t, o.symbol)),
        should_stop=lambda: len(seen) >= 2,
    )
    assert seen == [(1, 3, "FAKEA"), (2, 3, "FAKEB")]
    assert len(outcomes) == 2


def test_unknown_symbol_fails_cleanly(store: MarketDataStore) -> None:
    outcome = make_ingestor(store, [FakeProvider()], Clock(utc(2024, 3, 13, 22))).refresh_symbol(
        "FAKEZ"
    )
    assert outcome.status is IngestStatus.FAILED and "unknown symbol" in (outcome.error or "")
