"""Facade over the data layer for the API: coverage, bars, quality, refresh jobs."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from shadowdesk.data.calendars import calendar_for_symbol, last_completed_session
from shadowdesk.data.ingest import Clock, Ingestor, IngestOutcome, IngestStatus
from shadowdesk.data.providers.base import DataProvider
from shadowdesk.data.quality import CheckStatus, QualityReport, QualityRepository
from shadowdesk.data.store import MarketDataStore
from shadowdesk.data.symbols import normalize_symbol
from shadowdesk.data.universes import UniverseRegistry
from shadowdesk.jobs.runner import EventLevel, JobContext, JobFn
from shadowdesk.settings import DataSettings

ProviderFactory = Callable[[], Sequence[DataProvider]]


@dataclass(frozen=True, slots=True)
class SymbolCoverage:
    symbol: str
    provider: str | None
    first_date: dt.date | None
    last_date: dt.date | None
    bars: int
    years: float
    last_ingested_at: dt.datetime | None
    quality: CheckStatus | None
    quality_checked_at: dt.datetime | None
    content_hash: str | None
    up_to_date: bool


class DataService:
    def __init__(
        self,
        *,
        store: MarketDataStore,
        quality: QualityRepository,
        universes: UniverseRegistry,
        providers: ProviderFactory,
        settings: DataSettings,
        clock: Clock,
    ) -> None:
        self.store = store
        self.quality = quality
        self.universes = universes
        self.providers = providers
        self.settings = settings
        self.clock = clock

    def coverage(self, symbols: Sequence[str] | None = None) -> list[SymbolCoverage]:
        """Coverage for the given symbols (missing ones included) or for everything stored."""
        stored = {(row.symbol, row.provider): row for row in self.store.coverage()}
        reports = {r.symbol: r for r in self.quality.load_all()}
        wanted = (
            [normalize_symbol(s) for s in symbols]
            if symbols is not None
            else sorted({sym for sym, _ in stored})
        )
        now = self.clock()
        out: list[SymbolCoverage] = []
        for sym in wanted:
            provider = self.store.primary_provider(sym)
            row = stored.get((sym, provider)) if provider else None
            report = reports.get(sym)
            if row is None:
                out.append(
                    SymbolCoverage(sym, None, None, None, 0, 0.0, None, None, None, None, False)
                )
                continue
            expected_last = last_completed_session(calendar_for_symbol(sym), now)
            out.append(
                SymbolCoverage(
                    symbol=sym,
                    provider=row.provider,
                    first_date=row.first_date,
                    last_date=row.last_date,
                    bars=row.bars,
                    years=round((row.last_date - row.first_date).days / 365.25, 2),
                    last_ingested_at=row.last_ingested_at,
                    quality=report.status if report else None,
                    quality_checked_at=report.checked_at if report else None,
                    content_hash=report.content_hash if report else None,
                    up_to_date=row.last_date >= expected_last,
                )
            )
        return out

    def quality_reports(self) -> list[QualityReport]:
        return self.quality.load_all()

    def ingestor(self) -> Ingestor:
        return Ingestor(
            store=self.store,
            quality=self.quality,
            providers=self.providers(),
            settings=self.settings,
            clock=self.clock,
        )

    def refresh_job(self, symbols: Sequence[str], *, full: bool) -> JobFn:
        """A job that ingests ``symbols`` one by one, reporting each outcome."""
        targets = [normalize_symbol(s) for s in symbols]

        def run(ctx: JobContext) -> dict[str, Any]:
            ingestor = self.ingestor()
            mode = "full re-ingest" if full else "incremental update"
            ctx.report(f"Refreshing {len(targets)} symbol(s), {mode}", progress=0.0)

            def progress(done: int, total: int, outcome: IngestOutcome) -> None:
                ctx.report(_describe(outcome), progress=done / total, level=_level(outcome))
                for message in outcome.messages:
                    ctx.report(f"{outcome.symbol}: {message}", level=EventLevel.WARN)

            outcomes = ingestor.refresh_many(
                targets, full=full, on_progress=progress, should_stop=lambda: ctx.cancel_requested
            )
            ctx.raise_if_cancelled()
            failed = [o.symbol for o in outcomes if o.status is IngestStatus.FAILED]
            summary = f"{len(outcomes) - len(failed)} of {len(outcomes)} symbol(s) refreshed" + (
                f"; failed: {', '.join(failed)}" if failed else ""
            )
            ctx.report(summary, level=EventLevel.WARN if failed else EventLevel.INFO)
            return {
                "summary": summary,
                "failed": failed,
                "outcomes": [_outcome_json(o) for o in outcomes],
            }

        return run


def _describe(o: IngestOutcome) -> str:
    if o.status is IngestStatus.FAILED:
        return f"{o.symbol}: failed ({o.error})"
    if o.status is IngestStatus.UP_TO_DATE:
        return f"{o.symbol}: already up to date ({o.last_date})"
    kind = "full history" if o.full else "incremental"
    return (
        f"{o.symbol}: {o.new_bars} new bar(s), {kind}, {o.first_date} to {o.last_date}, "
        f"quality {o.quality.value if o.quality else 'n/a'} [{o.provider}]"
    )


def _level(o: IngestOutcome) -> EventLevel:
    if o.status is IngestStatus.FAILED or o.quality is CheckStatus.ERROR:
        return EventLevel.ERROR
    if o.fallback_from or o.quality is CheckStatus.WARN:
        return EventLevel.WARN
    return EventLevel.INFO


def _outcome_json(o: IngestOutcome) -> dict[str, Any]:
    data = asdict(o)
    for key, value in data.items():
        if isinstance(value, dt.date):
            data[key] = value.isoformat()
        elif hasattr(value, "value"):
            data[key] = value.value
    return data
