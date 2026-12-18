"""Incremental ingestion: provider -> raw Parquet store -> quality report.

The rules, all visible in the job log and ``var/logs``:

* Only **completed sessions** are stored (see ``calendars.last_completed_session``).
* **Incremental by default.** An update fetches from a few sessions before the last
  stored bar (``overlap_sessions``) to today and appends the new sessions.
* **Revisions are never patched silently.** If the re-fetched overlap disagrees
  with what is stored:

  - a different price means the provider restated history, for example after
    a late split. The symbol is fully re-ingested and the job log says why.
  - a different volume only means the late consolidated volume arrived. Those
    overlap rows are replaced and the job log lists how many.

* **Fallback is explicit.** If the primary provider fails, the next provider is
  tried, and the outcome records that a fallback served the data.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum

import polars as pl

from shadowdesk.data.calendars import (
    calendar_for_symbol,
    currency_for_symbol,
    last_completed_session,
    previous_session,
)
from shadowdesk.data.providers.base import DataProvider, ProviderError
from shadowdesk.data.quality import (
    PROVIDERS_WITHOUT_ACTIONS,
    CheckStatus,
    QualityRepository,
    run_checks,
)
from shadowdesk.data.schema import ACTION_SCHEMA, BAR_SCHEMA, PRICE_COLUMNS, conform
from shadowdesk.data.store import MarketDataStore
from shadowdesk.data.symbols import normalize_symbol
from shadowdesk.log import get_logger
from shadowdesk.settings import DataSettings

log = get_logger(__name__)

#: Relative difference above which a re-fetched price counts as a revision.
REVISION_TOLERANCE = 1e-6

Clock = Callable[[], dt.datetime]


class IngestStatus(StrEnum):
    UPDATED = "updated"
    UP_TO_DATE = "up_to_date"
    FAILED = "failed"


@dataclass(slots=True)
class IngestOutcome:
    symbol: str
    status: IngestStatus
    provider: str | None = None
    new_bars: int = 0
    total_bars: int = 0
    first_date: dt.date | None = None
    last_date: dt.date | None = None
    full: bool = False
    fallback_from: str | None = None
    quality: CheckStatus | None = None
    error: str | None = None
    messages: list[str] = field(default_factory=list)


class _Revision(Exception):  # noqa: N818 - internal control flow, not an error for callers
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class Ingestor:
    def __init__(
        self,
        *,
        store: MarketDataStore,
        quality: QualityRepository,
        providers: Sequence[DataProvider],
        settings: DataSettings,
        clock: Clock,
    ) -> None:
        self.store = store
        self.quality = quality
        self.providers = list(providers)
        self.settings = settings
        self.clock = clock

    def refresh_symbol(self, symbol: str, *, full: bool = False) -> IngestOutcome:
        sym = normalize_symbol(symbol)
        calendar = calendar_for_symbol(sym)
        now = self.clock()
        end = last_completed_session(calendar, now)
        candidates = [p for p in self.providers if p.supports(sym)]
        if not candidates:
            return IngestOutcome(sym, IngestStatus.FAILED, error="no provider supports this symbol")

        errors: list[str] = []
        for position, provider in enumerate(candidates):
            try:
                outcome = self._ingest_with(provider, sym, calendar, end, now, full=full)
            except ProviderError as exc:
                log.warning(
                    "ingest_provider_failed", symbol=sym, provider=provider.name, error=exc.message
                )
                errors.append(f"{provider.name}: {exc.message}")
                continue
            if position > 0:
                outcome.fallback_from = candidates[0].name
                outcome.messages.insert(
                    0, f"{'; '.join(errors)}; data served by fallback {provider.name}"
                )
            log.info(
                "ingest_done",
                symbol=sym,
                provider=provider.name,
                status=outcome.status.value,
                new_bars=outcome.new_bars,
                full=outcome.full,
                fallback_from=outcome.fallback_from,
            )
            return outcome
        log.error("ingest_failed", symbol=sym, errors=errors)
        return IngestOutcome(sym, IngestStatus.FAILED, error="; ".join(errors))

    # ------------------------------------------------------------------ internals

    def _ingest_with(
        self,
        provider: DataProvider,
        sym: str,
        calendar: str,
        end: dt.date,
        now: dt.datetime,
        *,
        full: bool,
    ) -> IngestOutcome:
        existing = self.store.read_raw_bars(sym, provider.name)
        if full or existing.is_empty():
            return self._full(provider, sym, calendar, end, now, existing, reason=None)

        last = existing["session_date"].max()
        if not isinstance(last, dt.date):  # pragma: no cover - non-empty frame always has a max
            raise TypeError("unexpected empty date column")
        if last >= end:
            outcome = self._finish(provider, sym, calendar, now, new_bars=0, full=False)
            outcome.status = IngestStatus.UP_TO_DATE
            return outcome

        first = existing["session_date"].min()
        start = previous_session(calendar, last, self.settings.overlap_sessions)
        if isinstance(first, dt.date):
            start = max(start, first)
        fetched = provider.fetch_bars(sym, start, end)
        fetched_actions = provider.fetch_actions(sym, start, end)
        try:
            bars, revised_volumes = self._merge_incremental(existing, fetched, last, sym, now)
            actions = self._merge_actions(sym, provider, fetched_actions, last)
        except _Revision as rev:
            log.warning("ingest_revision", symbol=sym, provider=provider.name, reason=rev.reason)
            return self._full(provider, sym, calendar, end, now, existing, reason=rev.reason)

        new_bars = bars.height - existing.height
        self.store.write_bars(provider.name, sym, bars)
        if actions is not None:
            self.store.write_actions(sym, actions)
        outcome = self._finish(provider, sym, calendar, now, new_bars=new_bars, full=False)
        if revised_volumes:
            outcome.messages.append(
                f"provider revised the volume of {revised_volumes} recent bar(s); "
                "stored values updated"
            )
        return outcome

    def _full(
        self,
        provider: DataProvider,
        sym: str,
        calendar: str,
        end: dt.date,
        now: dt.datetime,
        existing: pl.DataFrame,
        *,
        reason: str | None,
    ) -> IngestOutcome:
        fetched = provider.fetch_bars(sym, self.settings.history_start, end)
        actions = provider.fetch_actions(sym, self.settings.history_start, end)
        bars = self._with_metadata(fetched, sym, now)
        if not existing.is_empty():
            # Keep the original ingestion time of bars that did not change (audit trail).
            bars = _preserve_ingested_at(bars, existing)
        self.store.write_bars(provider.name, sym, bars)
        if provider.name not in PROVIDERS_WITHOUT_ACTIONS:
            self.store.write_actions(sym, actions.filter(pl.col("ex_date") <= end))
        outcome = self._finish(
            provider, sym, calendar, now, new_bars=bars.height - existing.height, full=True
        )
        if reason is not None:
            outcome.messages.append(f"full re-ingest: {reason}")
        return outcome

    def _finish(
        self,
        provider: DataProvider,
        sym: str,
        calendar: str,
        now: dt.datetime,
        *,
        new_bars: int,
        full: bool,
    ) -> IngestOutcome:
        bars = self.store.read_raw_bars(sym, provider.name)
        report = run_checks(
            symbol=sym,
            provider=provider.name,
            calendar=calendar,
            bars=bars,
            actions=self.store.read_actions(sym),
            content_hash=self.store.content_hash(sym, provider.name),
            now=now,
        )
        self.quality.save(report)
        return IngestOutcome(
            symbol=sym,
            status=IngestStatus.UPDATED,
            provider=provider.name,
            new_bars=max(new_bars, 0),
            total_bars=report.bars,
            first_date=report.first_date,
            last_date=report.last_date,
            full=full,
            quality=report.status,
        )

    def _with_metadata(self, fetched: pl.DataFrame, sym: str, now: dt.datetime) -> pl.DataFrame:
        return conform(
            fetched.with_columns(
                pl.lit(currency_for_symbol(sym)).alias("currency"),
                pl.lit(calendar_for_symbol(sym)).alias("exchange"),
                pl.lit(now).cast(pl.Datetime("us", "UTC")).alias("ingested_at"),
            ),
            BAR_SCHEMA,
        )

    def _merge_incremental(
        self,
        existing: pl.DataFrame,
        fetched: pl.DataFrame,
        last: dt.date,
        sym: str,
        now: dt.datetime,
    ) -> tuple[pl.DataFrame, int]:
        overlap_new = fetched.filter(pl.col("session_date") <= last)
        if overlap_new.is_empty():
            raise _Revision("the provider returned none of the overlap sessions")
        overlap_old = existing.filter(pl.col("session_date") >= overlap_new["session_date"].min())
        joined = overlap_old.join(overlap_new, on="session_date", how="full", suffix="_new")
        if joined.filter(
            pl.col("session_date").is_null() | pl.col("session_date_new").is_null()
        ).height:
            raise _Revision("the re-fetched overlap has different sessions than the stored bars")
        for col in PRICE_COLUMNS:
            diff = joined.filter(
                (
                    (pl.col(col) - pl.col(f"{col}_new")).abs()
                    > REVISION_TOLERANCE * pl.col(col).abs()
                )
                | (pl.col(col).is_null() != pl.col(f"{col}_new").is_null())
            )
            if diff.height:
                first = min(diff["session_date"].to_list())
                raise _Revision(f"stored {col} prices differ from the provider from {first}")

        volume_changed = joined.filter(pl.col("volume").ne_missing(pl.col("volume_new")))[
            "session_date"
        ].to_list()
        merged = existing
        if volume_changed:
            replacement = self._with_metadata(
                overlap_new.filter(pl.col("session_date").is_in(volume_changed)), sym, now
            )
            merged = pl.concat(
                [merged.filter(~pl.col("session_date").is_in(volume_changed)), replacement]
            )
        appended = self._with_metadata(fetched.filter(pl.col("session_date") > last), sym, now)
        return pl.concat([merged, appended]).sort("session_date"), len(volume_changed)

    def _merge_actions(
        self, sym: str, provider: DataProvider, fetched: pl.DataFrame, last: dt.date
    ) -> pl.DataFrame | None:
        """Union stored and fetched actions. Changing or adding a past one is a revision."""
        if provider.name in PROVIDERS_WITHOUT_ACTIONS:
            return None
        stored = self.store.read_actions(sym)
        known = {(d, t): v for d, t, v in stored.select("ex_date", "type", "value").iter_rows()}
        for ex_date, kind, value in fetched.select("ex_date", "type", "value").iter_rows():
            previous = known.get((ex_date, kind))
            if previous is None and ex_date <= last:
                raise _Revision(f"provider now reports a {kind} on {ex_date} not stored before")
            if previous is not None and abs(previous - value) > REVISION_TOLERANCE * abs(previous):
                raise _Revision(f"{kind} on {ex_date} changed from {previous:g} to {value:g}")
        merged = pl.concat([stored, conform(fetched, ACTION_SCHEMA)]).unique(
            subset=["ex_date", "type"], keep="first"
        )
        return merged.sort("ex_date", "type")

    def refresh_many(
        self,
        symbols: Sequence[str],
        *,
        full: bool = False,
        on_progress: Callable[[int, int, IngestOutcome], None] | None = None,
        should_stop: Callable[[], bool] | None = None,
    ) -> list[IngestOutcome]:
        outcomes: list[IngestOutcome] = []
        for i, symbol in enumerate(symbols):
            if should_stop is not None and should_stop():
                break
            outcome = self.refresh_symbol(symbol, full=full)
            outcomes.append(outcome)
            if on_progress is not None:
                on_progress(i + 1, len(symbols), outcome)
        return outcomes


def _preserve_ingested_at(bars: pl.DataFrame, existing: pl.DataFrame) -> pl.DataFrame:
    keys = ["session_date", *PRICE_COLUMNS, "volume"]
    old = existing.select([*keys, pl.col("ingested_at").alias("old_ingested_at")])
    joined = bars.join(old, on=keys, how="left", nulls_equal=True)
    return conform(
        joined.with_columns(pl.coalesce("old_ingested_at", "ingested_at").alias("ingested_at")),
        BAR_SCHEMA,
    )
