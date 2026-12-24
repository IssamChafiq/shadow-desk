"""Tables of the application database.

``jobs`` and ``job_events`` are the durable job queue: the API
inserts jobs, the worker claims and runs them, and every progress line is an
event row the API streams to the UI. ``workers`` lists live workers. ``runs``
indexes the stored backtests (their tables stay in Parquet files) and holds
each run's trial number within its research family.
``trials`` is the registry of every configuration tried (the count behind the
Deflated Sharpe Ratio), ``studies`` indexes sweeps, walk-forwards and
robustness analyses, and ``vault_unlocks`` logs each opening of the hold-out
period.

The schema is changed only through Alembic migrations in ``db/migrations``.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Dialect,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class UTCDateTime(TypeDecorator[dt.datetime]):
    """Timezone-aware UTC datetimes, stored as naive UTC (SQLite has no time zones)."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: dt.datetime | None, dialect: Dialect) -> dt.datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime: pass an aware UTC datetime")
        return value.astimezone(dt.UTC).replace(tzinfo=None)

    def process_result_value(self, value: Any, dialect: Dialect) -> dt.datetime | None:
        if value is None:
            return None
        if not isinstance(value, dt.datetime):
            raise TypeError(f"expected a datetime from the database, got {value!r}")
        return value.replace(tzinfo=dt.UTC)


class Base(DeclarativeBase):
    pass


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(200))
    lane: Mapped[str] = mapped_column(String(16))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    state: Mapped[str] = mapped_column(String(16))
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime)
    started_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime, nullable=True)
    finished_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime, nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    worker_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    heartbeat_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime, nullable=True)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        Index("ix_jobs_queue", "state", "lane", "created_at"),
        Index("ix_jobs_created_at", "created_at"),
    )


class JobEventRow(Base):
    __tablename__ = "job_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"))
    at: Mapped[dt.datetime] = mapped_column(UTCDateTime)
    type: Mapped[str] = mapped_column(String(16))
    level: Mapped[str] = mapped_column(String(8))
    message: Mapped[str] = mapped_column(Text)
    progress: Mapped[float | None] = mapped_column(Float, nullable=True)
    state: Mapped[str | None] = mapped_column(String(16), nullable=True)

    __table_args__ = (Index("ix_job_events_job", "job_id", "id"),)


class WorkerRow(Base):
    """A live worker process; its heartbeat tells the API whether jobs will be picked up."""

    __tablename__ = "workers"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    pid: Mapped[int] = mapped_column(Integer)
    processes: Mapped[int] = mapped_column(Integer)
    started_at: Mapped[dt.datetime] = mapped_column(UTCDateTime)
    heartbeat_at: Mapped[dt.datetime] = mapped_column(UTCDateTime)


class RunIndex(Base):
    __tablename__ = "runs"

    run_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime)
    strategy: Mapped[str] = mapped_column(String(64))
    research_family: Mapped[str] = mapped_column(String(200))
    universe: Mapped[str | None] = mapped_column(String(100), nullable=True)
    engine: Mapped[str] = mapped_column(String(32))
    price_basis: Mapped[str] = mapped_column(String(32))
    config_hash: Mapped[str] = mapped_column(String(64))
    trial_number: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    sharpe: Mapped[float | None] = mapped_column(Float, nullable=True)
    sleeves: Mapped[str | None] = mapped_column(String(400), nullable=True)
    """Sleeve strategy ids of a composite run, comma-delimited on both ends (",a,b,")."""
    post_vault: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    """Made after the vault was unlocked, so the hold-out may have influenced it."""

    __table_args__ = (
        Index("ix_runs_family", "research_family", "trial_number"),
        Index("ix_runs_created_at", "created_at"),
        Index("ix_runs_strategy", "strategy"),
    )


class PaperAccountRow(Base):
    """A paper account: a frozen strategy configuration run forward one session at a time."""

    __tablename__ = "paper_accounts"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    colour: Mapped[str] = mapped_column(String(16))
    config_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    config_hash: Mapped[str] = mapped_column(String(64))
    source_run_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    inception_date: Mapped[dt.date] = mapped_column(Date)
    initial_capital_cents: Mapped[int] = mapped_column(Integer)
    calendar: Mapped[str] = mapped_column(String(8))
    state: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime)
    archived_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime, nullable=True)

    __table_args__ = (Index("ix_paper_accounts_state", "state", "created_at"),)


class PaperSessionRow(Base):
    """Run status of one (account, session date). Mutable: status is not journal data."""

    __tablename__ = "paper_sessions"

    account_id: Mapped[str] = mapped_column(
        ForeignKey("paper_accounts.id", ondelete="RESTRICT"), primary_key=True
    )
    session_date: Mapped[dt.date] = mapped_column(Date, primary_key=True)
    status: Mapped[str] = mapped_column(String(24))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_retry_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[dt.datetime] = mapped_column(UTCDateTime)

    __table_args__ = (Index("ix_paper_sessions_status", "status", "next_retry_at"),)


class JournalEntryRow(Base):
    """One revision of one account-day. Append-only: triggers reject UPDATE and DELETE."""

    __tablename__ = "journal_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("paper_accounts.id", ondelete="RESTRICT"))
    session_date: Mapped[dt.date] = mapped_column(Date)
    revision: Mapped[int] = mapped_column(Integer)
    backfilled: Mapped[bool] = mapped_column(Boolean)
    kind: Mapped[str] = mapped_column(String(16))
    fills_json: Mapped[list[Any]] = mapped_column(JSON)
    orders_json: Mapped[list[Any]] = mapped_column(JSON)
    positions_json: Mapped[list[Any]] = mapped_column(JSON)
    equity_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    metrics_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    bars_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    snapshot_hash: Mapped[str] = mapped_column(String(64))
    content_hash: Mapped[str] = mapped_column(String(64))
    code_version: Mapped[str] = mapped_column(String(64))
    data_revision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime)

    __table_args__ = (
        UniqueConstraint("account_id", "session_date", "revision", name="uq_journal_revision"),
    )


class NotificationRow(Base):
    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime)
    level: Mapped[str] = mapped_column(String(8))
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    account_id: Mapped[str | None] = mapped_column(
        ForeignKey("paper_accounts.id", ondelete="RESTRICT"), nullable=True
    )
    session_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    read_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime, nullable=True)

    __table_args__ = (Index("ix_notifications_created", "created_at"),)


class AppSettingRow(Base):
    """A user setting (schedule, costs, flags) as JSON, by key."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value_json: Mapped[Any] = mapped_column(JSON)
    updated_at: Mapped[dt.datetime] = mapped_column(UTCDateTime)


class TrialRow(Base):
    """One configuration tried, whatever tried it (a run, a sweep point, a candidate)."""

    __tablename__ = "trials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime)
    research_family: Mapped[str] = mapped_column(String(200))
    source: Mapped[str] = mapped_column(String(16))
    source_id: Mapped[str] = mapped_column(String(40))
    config_hash: Mapped[str] = mapped_column(String(64))
    sharpe: Mapped[float | None] = mapped_column(Float, nullable=True)
    """Annualised."""
    post_vault: Mapped[bool] = mapped_column(Boolean)

    __table_args__ = (Index("ix_trials_family", "research_family"),)


class StudyRow(Base):
    """A sweep, walk-forward or robustness analysis; its result is a JSON file."""

    __tablename__ = "studies"

    study_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime)
    finished_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime, nullable=True)
    research_family: Mapped[str] = mapped_column(String(200))
    base_run_id: Mapped[str] = mapped_column(String(40))
    job_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    label: Mapped[str] = mapped_column(String(200))
    request_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    post_vault: Mapped[bool] = mapped_column(Boolean)

    __table_args__ = (Index("ix_studies_kind", "kind", "created_at"),)


class VaultUnlockRow(Base):
    """One logged unlock of the vault. Append-only: triggers reject UPDATE and DELETE."""

    __tablename__ = "vault_unlocks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    unlocked_at: Mapped[dt.datetime] = mapped_column(UTCDateTime)
    period_start: Mapped[dt.date] = mapped_column(Date)
    period_end: Mapped[dt.date] = mapped_column(Date)
    reason: Mapped[str] = mapped_column(String(500))
