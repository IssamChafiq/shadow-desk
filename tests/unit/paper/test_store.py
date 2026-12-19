"""Paper store: account validation, append-only journal, revisions, migration."""

from __future__ import annotations

import datetime as dt

import pytest
from alembic import command
from sqlalchemy.exc import DatabaseError

from shadowdesk.core.config import RunConfig
from shadowdesk.data.schema import PriceBasis
from shadowdesk.db.engine import Database
from shadowdesk.db.migrate import alembic_config, current_revision, upgrade
from shadowdesk.paper.models import EntryKind, JournalPayload, SessionStatus
from shadowdesk.paper.store import (
    InvalidPaperAccountError,
    PaperAccountNotFoundError,
    PaperStore,
    canonical_hash,
)

D = dt.date


def _config(**over: object) -> RunConfig:
    base: dict[str, object] = {
        "strategy": "buy_and_hold",
        "symbols": ["FAKEA", "FAKEB"],
        "start": D(2024, 1, 2),
        "end": D(2024, 6, 28),
        "price_basis": PriceBasis.RAW_WITH_ACTIONS,
    }
    return RunConfig.model_validate({**base, **over})


def _payload(day: dt.date, **over: object) -> JournalPayload:
    base: dict[str, object] = {
        "session_date": day,
        "kind": EntryKind.LIVE,
        "equity": {"equity_cents": 10_000_000},
        "snapshot": {"cash_cents": 10_000_000},
        "code_version": "test",
    }
    return JournalPayload.model_validate({**base, **over})


def test_account_roundtrip_and_defaults(store: PaperStore) -> None:
    config = _config()
    account = store.create_account(name="  Trend  ", config=config)
    assert account.name == "Trend"
    assert account.initial_capital_cents == 10_000_000
    assert account.inception_date == config.start
    assert account.config_hash == config.config_hash()
    assert store.get_account(account.id) == account
    assert [a.id for a in store.list_accounts()] == [account.id]
    with pytest.raises(PaperAccountNotFoundError):
        store.get_account("pa-missing")


def test_creation_rejects_adjusted_basis(store: PaperStore) -> None:
    with pytest.raises(InvalidPaperAccountError, match="raw_with_actions"):
        store.create_account(name="x", config=_config(price_basis=PriceBasis.ADJUSTED))


def test_creation_rejects_bad_calendar(store: PaperStore) -> None:
    with pytest.raises(InvalidPaperAccountError, match="unsupported calendar"):
        store.create_account(name="x", config=_config(), calendar="XLON")
    with pytest.raises(InvalidPaperAccountError, match="one calendar"):
        store.create_account(name="x", config=_config(symbols=["FAKEA", "FAKE.PA"]))
    with pytest.raises(InvalidPaperAccountError, match="one calendar"):
        store.create_account(name="x", config=_config(), calendar="XPAR")
    with pytest.raises(InvalidPaperAccountError, match="name"):
        store.create_account(name=" ", config=_config())


def test_append_allocates_revisions(store: PaperStore) -> None:
    account = store.create_account(name="a", config=_config())
    day = D(2024, 1, 3)
    other = D(2024, 1, 4)
    first = store.append_entry(account.id, _payload(day))
    second = store.append_entry(account.id, _payload(day, kind=EntryKind.RECOMPUTE))
    third = store.append_entry(account.id, _payload(other))
    assert (first.revision, second.revision, third.revision) == (1, 2, 1)
    assert first.snapshot_hash == canonical_hash({"cash_cents": 10_000_000})
    assert first.content_hash == second.content_hash or first.kind != second.kind

    latest = store.latest_entry(account.id, day)
    assert latest is not None and latest.revision == 2 and latest.kind is EntryKind.RECOMPUTE
    assert store.latest_entry(account.id, D(2024, 1, 5)) is None
    current = store.entries_between(account.id, day, other)
    assert [(e.session_date, e.revision) for e in current] == [(day, 2), (other, 1)]
    everything = store.entries_between(account.id, day, other, all_revisions=True)
    assert [(e.session_date, e.revision) for e in everything] == [(day, 1), (day, 2), (other, 1)]


def test_raw_sql_cannot_change_or_delete_a_journal_row(db: Database, store: PaperStore) -> None:
    account = store.create_account(name="a", config=_config())
    store.append_entry(account.id, _payload(D(2024, 1, 3)))
    with pytest.raises(DatabaseError, match="journal entries are immutable"), db.write() as conn:
        conn.exec_driver_sql("UPDATE journal_entries SET kind = 'live'")
    with pytest.raises(DatabaseError, match="journal entries are immutable"), db.write() as conn:
        conn.exec_driver_sql("DELETE FROM journal_entries")
    entries = store.entries_between(account.id, D(2024, 1, 1), D(2024, 12, 31))
    assert len(entries) == 1


def test_archiving_keeps_journals(db: Database, store: PaperStore) -> None:
    account = store.create_account(name="a", config=_config())
    store.append_entry(account.id, _payload(D(2024, 1, 3)))
    archived = store.archive_account(account.id)
    assert archived.state.value == "archived" and archived.archived_at is not None
    assert store.list_accounts() == []
    assert [a.id for a in store.list_accounts(include_archived=True)] == [account.id]
    assert len(store.entries_between(account.id, D(2024, 1, 1), D(2024, 12, 31))) == 1
    with pytest.raises(InvalidPaperAccountError, match="archived"):
        store.append_entry(account.id, _payload(D(2024, 1, 4)))
    with pytest.raises(DatabaseError), db.write() as conn:  # RESTRICT: no orphaned journal
        conn.exec_driver_sql("DELETE FROM paper_accounts")


def test_session_status_upsert(store: PaperStore) -> None:
    account = store.create_account(name="a", config=_config())
    day = D(2024, 1, 3)
    assert store.get_session(account.id, day) is None
    waiting = store.upsert_session(
        account.id, day, SessionStatus.WAITING_FOR_DATA, reason="no bar", count_attempt=True
    )
    assert waiting.attempts == 1 and waiting.reason == "no bar"
    again = store.upsert_session(
        account.id, day, SessionStatus.WAITING_FOR_DATA, count_attempt=True
    )
    assert again.attempts == 2
    done = store.upsert_session(account.id, day, SessionStatus.DONE)
    assert done.status is SessionStatus.DONE and done.attempts == 2 and done.reason is None


def test_migration_down_and_up(db: Database) -> None:
    config = alembic_config()
    with db.write() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0002")
    assert current_revision(db) == "0002"
    with db.read() as conn:
        tables = {r[0] for r in conn.exec_driver_sql("SELECT name FROM sqlite_master")}
    assert not tables & {"paper_accounts", "journal_entries", "journal_entries_no_update"}
    assert upgrade(db) == "0003"
