"""Storage of paper accounts and their append-only journal.

The journal is the account's audit trail: what it held, what it did and why,
day by day. Nothing may rewrite it, so the database itself refuses UPDATE and
DELETE on ``journal_entries`` (triggers in migration 0003). A recompute after
a data correction appends a higher revision of the same account-day; readers
use the highest one, and the earlier ones stay as evidence of what was
believed at the time.

Session status (waiting for data, retries) is operational, not history, so it
lives in a separate mutable table.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import secrets
from typing import Any

from sqlalchemy import Connection, func, insert, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from shadowdesk.core.config import RunConfig
from shadowdesk.data.calendars import SUPPORTED_CALENDARS, calendar_for_symbol
from shadowdesk.data.schema import PriceBasis
from shadowdesk.db.engine import Database
from shadowdesk.db.models import JournalEntryRow, PaperAccountRow, PaperSessionRow
from shadowdesk.paper.models import (
    AccountState,
    EntryKind,
    JournalEntry,
    JournalPayload,
    PaperAccount,
    SessionRecord,
    SessionStatus,
)

DEFAULT_COLOUR = "#4f46e5"


class PaperAccountNotFoundError(KeyError):
    pass


class InvalidPaperAccountError(ValueError):
    """The configuration cannot run as a paper account."""


def canonical_hash(value: Any) -> str:
    """SHA-256 of canonical JSON (sorted keys, compact separators, no NaN).

    Two equal payloads always hash alike, so a hash proves a journal entry or
    an engine snapshot is the one that was written.
    """
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)
    return hashlib.sha256(text.encode()).hexdigest()


def content_hash(payload: JournalPayload) -> str:
    """Hash of everything the entry reports (the snapshot has its own hash)."""
    body = payload.model_dump(mode="json", exclude={"snapshot", "code_version"})
    return canonical_hash(body)


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def _account(row: PaperAccountRow) -> PaperAccount:
    return PaperAccount(
        id=row.id,
        name=row.name,
        colour=row.colour,
        config=row.config_json,
        config_hash=row.config_hash,
        source_run_id=row.source_run_id,
        inception_date=row.inception_date,
        initial_capital_cents=row.initial_capital_cents,
        calendar=row.calendar,
        state=AccountState(row.state),
        created_at=row.created_at,
        archived_at=row.archived_at,
    )


def _entry(row: JournalEntryRow) -> JournalEntry:
    return JournalEntry(
        id=row.id,
        account_id=row.account_id,
        session_date=row.session_date,
        revision=row.revision,
        kind=EntryKind(row.kind),
        backfilled=row.backfilled,
        fills=row.fills_json,
        orders=row.orders_json,
        positions=row.positions_json,
        equity=row.equity_json,
        metrics=row.metrics_json,
        bars=row.bars_json,
        snapshot=row.snapshot_json,
        snapshot_hash=row.snapshot_hash,
        content_hash=row.content_hash,
        code_version=row.code_version,
        data_revision_note=row.data_revision_note,
        created_at=row.created_at,
    )


def _session(row: PaperSessionRow) -> SessionRecord:
    return SessionRecord(
        account_id=row.account_id,
        session_date=row.session_date,
        status=SessionStatus(row.status),
        attempts=row.attempts,
        next_retry_at=row.next_retry_at,
        reason=row.reason,
        updated_at=row.updated_at,
    )


def validate_paper_config(config: RunConfig, calendar: str) -> None:
    """Reject configurations a paper account cannot honour.

    Paper accounts see raw prices with dividends and splits as cash events,
    because that is what a broker statement would show; the adjusted basis is
    rewritten by every later dividend and exists for backtests only. An
    account also trades on exactly one exchange calendar, so its "one session
    per day" is unambiguous (explicit symbols must all belong to it).

    Sessions step the reference engine only, so a config naming another engine
    would record results under an engine that never ran.
    """
    if config.engine != "reference":
        raise InvalidPaperAccountError(
            f"paper accounts run on the reference engine, not {config.engine}"
        )
    if config.price_basis is not PriceBasis.RAW_WITH_ACTIONS:
        raise InvalidPaperAccountError(
            f"paper accounts use price basis raw_with_actions, not {config.price_basis.value}"
        )
    if calendar not in SUPPORTED_CALENDARS:
        raise InvalidPaperAccountError(
            f"unsupported calendar {calendar!r}; expected one of {SUPPORTED_CALENDARS}"
        )
    if config.symbols:
        calendars = {calendar_for_symbol(s) for s in config.symbols}
        if calendars != {calendar}:
            raise InvalidPaperAccountError(
                f"symbols trade on {sorted(calendars)}, account calendar is {calendar}: "
                "one calendar per account"
            )


class PaperStore:
    """Accounts, session status and the journal, in the application database."""

    def __init__(self, db: Database) -> None:
        self.db = db

    # -- accounts -------------------------------------------------------------------------

    def create_account(
        self,
        *,
        name: str,
        config: RunConfig,
        calendar: str = "XNYS",
        colour: str = DEFAULT_COLOUR,
        source_run_id: str | None = None,
        inception_date: dt.date | None = None,
    ) -> PaperAccount:
        """Open an account. Starting capital is the config's; inception defaults to its start."""
        validate_paper_config(config, calendar)
        if not name.strip():
            raise InvalidPaperAccountError("an account needs a name")
        row = PaperAccountRow(
            id="pa-" + secrets.token_hex(6),
            name=name.strip(),
            colour=colour,
            config_json=config.model_dump(mode="json"),
            config_hash=config.config_hash(),
            source_run_id=source_run_id,
            inception_date=inception_date or config.start,
            initial_capital_cents=round(config.initial_capital * 100),
            calendar=calendar,
            state=AccountState.ACTIVE.value,
            created_at=_now(),
            archived_at=None,
        )
        with self.db.write() as conn:
            conn.execute(
                insert(PaperAccountRow).values(
                    {c.name: getattr(row, c.name) for c in PaperAccountRow.__table__.columns}
                )
            )
        return _account(row)

    def get_account(self, account_id: str) -> PaperAccount:
        with self.db.read() as conn:
            return self._get_account(conn, account_id)

    @staticmethod
    def _get_account(conn: Connection, account_id: str) -> PaperAccount:
        row = conn.execute(
            select(PaperAccountRow).where(PaperAccountRow.id == account_id)
        ).one_or_none()
        if row is None:
            raise PaperAccountNotFoundError(account_id)
        return _account(PaperAccountRow(**row._asdict()))

    def list_accounts(self, *, include_archived: bool = False) -> list[PaperAccount]:
        query = select(PaperAccountRow).order_by(PaperAccountRow.created_at, PaperAccountRow.id)
        if not include_archived:
            query = query.where(PaperAccountRow.state == AccountState.ACTIVE.value)
        with self.db.read() as conn:
            return [_account(PaperAccountRow(**r._asdict())) for r in conn.execute(query)]

    def rename_account(
        self, account_id: str, *, name: str | None = None, colour: str | None = None
    ) -> PaperAccount:
        """Change the label or colour only; the frozen configuration is never touched."""
        values: dict[str, Any] = {}
        if name is not None:
            if not name.strip():
                raise InvalidPaperAccountError("an account needs a name")
            values["name"] = name.strip()
        if colour is not None:
            values["colour"] = colour
        with self.db.write() as conn:
            self._get_account(conn, account_id)
            if values:
                conn.execute(
                    update(PaperAccountRow).where(PaperAccountRow.id == account_id).values(**values)
                )
            return self._get_account(conn, account_id)

    def archive_account(self, account_id: str) -> PaperAccount:
        """Stop advancing an account. Its journal is kept untouched."""
        with self.db.write() as conn:
            self._get_account(conn, account_id)
            conn.execute(
                update(PaperAccountRow)
                .where(PaperAccountRow.id == account_id, PaperAccountRow.archived_at.is_(None))
                .values(state=AccountState.ARCHIVED.value, archived_at=_now())
            )
            return self._get_account(conn, account_id)

    # -- journal --------------------------------------------------------------------------

    def append_entry(self, account_id: str, payload: JournalPayload) -> JournalEntry:
        """Add the next revision of an account-day; never changes an existing entry.

        The revision (1 for the first version of the day) is read and used in
        one write transaction, so concurrent appenders cannot take the same number.
        """
        snapshot_hash = canonical_hash(payload.snapshot)
        digest = content_hash(payload)
        created = _now()
        with self.db.write() as conn:
            account = self._get_account(conn, account_id)
            if account.state is not AccountState.ACTIVE:
                raise InvalidPaperAccountError(f"account {account_id} is archived")
            latest = conn.execute(
                select(func.max(JournalEntryRow.revision)).where(
                    JournalEntryRow.account_id == account_id,
                    JournalEntryRow.session_date == payload.session_date,
                )
            ).scalar_one()
            revision = (latest or 0) + 1
            result = conn.execute(
                insert(JournalEntryRow).values(
                    account_id=account_id,
                    session_date=payload.session_date,
                    revision=revision,
                    backfilled=payload.backfilled,
                    kind=payload.kind.value,
                    fills_json=payload.fills,
                    orders_json=payload.orders,
                    positions_json=payload.positions,
                    equity_json=payload.equity,
                    metrics_json=payload.metrics,
                    bars_json=payload.bars,
                    snapshot_json=payload.snapshot,
                    snapshot_hash=snapshot_hash,
                    content_hash=digest,
                    code_version=payload.code_version,
                    data_revision_note=payload.data_revision_note,
                    created_at=created,
                )
            )
            entry_id = int(result.inserted_primary_key[0])  # type: ignore[index]
        return JournalEntry(
            **payload.model_dump(),
            id=entry_id,
            account_id=account_id,
            revision=revision,
            snapshot_hash=snapshot_hash,
            content_hash=digest,
            created_at=created,
        )

    def latest_entry(self, account_id: str, session_date: dt.date) -> JournalEntry | None:
        """The current version of an account-day: its highest revision."""
        query = (
            select(JournalEntryRow)
            .where(
                JournalEntryRow.account_id == account_id,
                JournalEntryRow.session_date == session_date,
            )
            .order_by(JournalEntryRow.revision.desc())
            .limit(1)
        )
        with self.db.read() as conn:
            row = conn.execute(query).one_or_none()
        return None if row is None else _entry(JournalEntryRow(**row._asdict()))

    def entries_between(
        self,
        account_id: str,
        start: dt.date,
        end: dt.date,
        *,
        all_revisions: bool = False,
    ) -> list[JournalEntry]:
        """Entries with ``start <= session_date <= end``, oldest first.

        By default only the current (highest) revision of each day; with
        ``all_revisions`` the superseded ones too.
        """
        query = (
            select(JournalEntryRow)
            .where(
                JournalEntryRow.account_id == account_id,
                JournalEntryRow.session_date >= start,
                JournalEntryRow.session_date <= end,
            )
            .order_by(JournalEntryRow.session_date, JournalEntryRow.revision)
        )
        with self.db.read() as conn:
            entries = [_entry(JournalEntryRow(**r._asdict())) for r in conn.execute(query)]
        if all_revisions:
            return entries
        current: dict[dt.date, JournalEntry] = {}
        for entry in entries:  # ascending revision: the last one wins
            current[entry.session_date] = entry
        return list(current.values())

    # -- session status -------------------------------------------------------------------

    def upsert_session(
        self,
        account_id: str,
        session_date: dt.date,
        status: SessionStatus,
        *,
        reason: str | None = None,
        next_retry_at: dt.datetime | None = None,
        count_attempt: bool = False,
    ) -> SessionRecord:
        """Set the run status of an account-day (mutable: it is not journal data)."""
        values: dict[str, Any] = {
            "status": status.value,
            "reason": reason,
            "next_retry_at": next_retry_at,
            "updated_at": _now(),
        }
        with self.db.write() as conn:
            self._get_account(conn, account_id)
            stmt = sqlite_insert(PaperSessionRow).values(
                account_id=account_id,
                session_date=session_date,
                attempts=1 if count_attempt else 0,
                **values,
            )
            attempts = PaperSessionRow.attempts + 1 if count_attempt else PaperSessionRow.attempts
            conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=["account_id", "session_date"],
                    set_={**values, "attempts": attempts},
                )
            )
            row = conn.execute(
                select(PaperSessionRow).where(
                    PaperSessionRow.account_id == account_id,
                    PaperSessionRow.session_date == session_date,
                )
            ).one()
        return _session(PaperSessionRow(**row._asdict()))

    def get_session(self, account_id: str, session_date: dt.date) -> SessionRecord | None:
        with self.db.read() as conn:
            row = conn.execute(
                select(PaperSessionRow).where(
                    PaperSessionRow.account_id == account_id,
                    PaperSessionRow.session_date == session_date,
                )
            ).one_or_none()
        return None if row is None else _session(PaperSessionRow(**row._asdict()))

    def waiting_sessions(self, account_id: str) -> list[SessionRecord]:
        """Days of the account that wait for data, oldest first."""
        with self.db.read() as conn:
            rows = conn.execute(
                select(PaperSessionRow)
                .where(
                    PaperSessionRow.account_id == account_id,
                    PaperSessionRow.status == SessionStatus.WAITING_FOR_DATA.value,
                )
                .order_by(PaperSessionRow.session_date)
            ).all()
        return [_session(PaperSessionRow(**row._asdict())) for row in rows]
