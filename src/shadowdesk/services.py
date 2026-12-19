"""Builds the application services from the settings.

The API and the worker processes build the same services; tests inject offline
providers and a fixed clock.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.data.providers import build_providers
from shadowdesk.data.quality import QualityRepository
from shadowdesk.data.service import DataService, ProviderFactory
from shadowdesk.data.store import MarketDataStore
from shadowdesk.data.universes import UniverseRegistry
from shadowdesk.db.engine import Database
from shadowdesk.db.migrate import upgrade
from shadowdesk.jobs.queue import JobQueue
from shadowdesk.paper.notify import NotificationStore, SessionNotifier
from shadowdesk.paper.session import PaperSessionService
from shadowdesk.paper.store import PaperStore
from shadowdesk.runs.service import RunService
from shadowdesk.runs.store import RunStore
from shadowdesk.settings import CONFIG_DIR, Settings
from shadowdesk.settings_service import SettingsService

Clock = Callable[[], dt.datetime]


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def build_data_service(
    settings: Settings,
    *,
    providers: ProviderFactory | None = None,
    clock: Clock | None = None,
    universes_dir: Path | None = None,
) -> DataService:
    data_dir = settings.paths.data_dir
    store = MarketDataStore(data_dir, settings.data.providers)
    return DataService(
        store=store,
        quality=QualityRepository(store.quality_path, data_dir / "quality"),
        universes=UniverseRegistry(
            universes_dir or CONFIG_DIR / "universes", settings.paths.user_universes_dir
        ),
        providers=providers or (lambda: build_providers(settings)),
        settings=settings.data,
        clock=clock or utc_now,
    )


@dataclass(slots=True)
class Services:
    db: Database
    queue: JobQueue
    data: DataService
    runs: RunService
    paper: PaperStore
    paper_sessions: PaperSessionService
    notifier: SessionNotifier
    settings: SettingsService

    def close(self) -> None:
        self.db.dispose()


def build_services(
    settings: Settings,
    *,
    providers: ProviderFactory | None = None,
    clock: Clock | None = None,
    migrate: bool = True,
) -> Services:
    """Open the database (migrating it to the latest schema) and wire every service."""
    db = Database(settings.paths.db_path)
    if migrate:
        upgrade(db)
    now = clock or utc_now
    settings_service = SettingsService(settings, db)
    data = build_data_service(settings, providers=providers, clock=now)
    runs = RunService(
        data=data,
        store=RunStore(settings.paths.results_dir / "runs", db),
        default_execution=lambda: ExecutionConfig.from_costs(settings_service.effective().costs),
        clock=now,
    )
    # Job timestamps and heartbeats always use the wall clock, even under a test clock.
    paper = PaperStore(db)
    return Services(
        db=db,
        queue=JobQueue(db),
        data=data,
        runs=runs,
        paper=paper,
        paper_sessions=PaperSessionService(store=paper, runs=runs, data=data, clock=now),
        notifier=SessionNotifier(
            paper=paper, notifications=NotificationStore(db), market=data.store
        ),
        settings=settings_service,
    )
