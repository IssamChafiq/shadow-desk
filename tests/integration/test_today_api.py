"""``GET /sessions/today``: where every active account stands."""

from __future__ import annotations

import dataclasses
import datetime as dt
from typing import Any

import polars as pl
import pytest

from _support.api import API
from _support.paper_api import CONFIG, FIRST, LAST, StillPaper
from shadowdesk.api.schemas.paper import FillView, OrderView
from shadowdesk.core.config import RunConfig
from shadowdesk.core.types import Fill
from shadowdesk.engines.reference.stepper import IntentState
from shadowdesk.jobs.handlers import execute_job
from shadowdesk.jobs.models import Lane
from shadowdesk.paper.models import PaperAccount, SessionStatus
from shadowdesk.paper.scheduler import MAX_ATTEMPTS
from shadowdesk.paper.session import missing_symbols

D = dt.date


def _account(rig: StillPaper, name: str = "Trend", inception: dt.date = FIRST) -> PaperAccount:
    return rig.services.paper.create_account(
        name=name, config=RunConfig.model_validate(CONFIG), inception_date=inception
    )


def _today(rig: StillPaper) -> list[dict[str, Any]]:
    response = rig.client.get(f"{API}/sessions/today")
    assert response.status_code == 200, response.text
    accounts: list[dict[str, Any]] = response.json()["accounts"]
    return accounts


def _drop_bar(rig: StillPaper, day: dt.date) -> None:
    """FAKEB never publishes ``day``."""
    rig.provider.bars["FAKEB"] = rig.provider.bars["FAKEB"].filter(pl.col("session_date") != day)


def test_today_without_accounts(still_paper: StillPaper) -> None:
    assert still_paper.client.get(f"{API}/sessions/today").json() == {"accounts": []}


def test_not_started_and_not_run(still_paper: StillPaper) -> None:
    later = _account(still_paper, "Later", D(2024, 4, 1))
    idle = _account(still_paper, "Idle")
    rows = {row["account_id"]: row for row in _today(still_paper)}

    assert rows[later.id]["state"] == "not_started"
    assert rows[later.id]["blocking_date"] is None
    assert rows[idle.id]["state"] == "not_run"
    assert rows[idle.id]["blocking_date"] == FIRST.isoformat()
    for row in rows.values():
        assert row["target"] == LAST.isoformat()
        assert row["status"] is None and row["missing"] == []
        assert row["latest"] is None and row["latest_date"] is None
        assert row["daily_pnl"] is None and row["daily_return"] is None

    # A record that is neither waiting nor failed still reads as not run.
    still_paper.services.paper.upsert_session(idle.id, FIRST, SessionStatus.PENDING)
    row = next(r for r in _today(still_paper) if r["account_id"] == idle.id)
    assert row["state"] == "not_run" and row["status"]["status"] == "pending"


def test_done_reports_the_day_and_drops_archived(still_paper: StillPaper) -> None:
    still_paper.ingest()
    account = _account(still_paper)
    gone = _account(still_paper, "Gone")
    still_paper.services.paper_sessions.run_until(account.id)
    still_paper.client.delete(f"{API}/paper-accounts/{gone.id}")

    (row,) = _today(still_paper)
    assert (row["account_id"], row["name"], row["colour"]) == (
        account.id,
        account.name,
        account.colour,
    )
    assert row["state"] == "done" and row["blocking_date"] is None and row["status"] is None
    assert row["latest_date"] == LAST.isoformat()
    entry = still_paper.services.paper.latest_entry(account.id, LAST)
    assert entry is not None
    assert row["latest"]["entry"]["content_hash"] == entry.content_hash
    assert row["daily_pnl"] == pytest.approx(entry.metrics["equity_change_cents"] / 100)
    assert row["daily_return"] == pytest.approx(entry.metrics["daily_return"])


def test_stuck_on_an_earlier_day_than_the_target(still_paper: StillPaper) -> None:
    _drop_bar(still_paper, D(2024, 3, 26))
    still_paper.ingest()
    account = _account(still_paper)
    still_paper.services.paper_sessions.run_until(account.id)

    (row,) = _today(still_paper)
    assert row["state"] == "waiting_for_data" and row["missing"] == ["FAKEB"]
    assert row["target"] == LAST.isoformat()
    assert row["blocking_date"] == "2024-03-26"
    assert row["status"]["status"] == "waiting_for_data" and row["status"]["attempts"] == 1
    assert row["latest_date"] == "2024-03-25" and row["latest"]["entry"] is not None
    assert row["daily_pnl"] is not None


def test_waiting_then_given_up_keeps_the_missing_symbols(still_paper: StillPaper) -> None:
    _drop_bar(still_paper, LAST)
    still_paper.ingest()
    _account(still_paper)

    for attempt in range(1, MAX_ATTEMPTS + 1):
        assert still_paper.client.post(f"{API}/sessions/run-today").status_code == 202
        job = still_paper.services.queue.claim(Lane.DATA, "test-worker")
        assert job is not None
        execute_job(still_paper.services, job.id, job.kind, job.payload)
        (row,) = _today(still_paper)
        assert row["status"]["attempts"] == attempt
        assert row["blocking_date"] == LAST.isoformat() and row["missing"] == ["FAKEB"]
        expected = "waiting_for_data" if attempt < MAX_ATTEMPTS else "failed"
        assert row["state"] == expected

    assert row["status"]["reason"].startswith("gave up after")


def test_failed_for_another_reason_names_no_symbols(still_paper: StillPaper) -> None:
    account = _account(still_paper)
    still_paper.services.paper.upsert_session(
        account.id, FIRST, SessionStatus.FAILED, reason="ValueError: boom"
    )
    (row,) = _today(still_paper)
    assert row["state"] == "failed" and row["missing"] == []
    assert row["status"]["reason"] == "ValueError: boom"


def test_missing_symbols_reads_both_reason_forms() -> None:
    assert missing_symbols("waiting for bars: FAKEA, FAKEB") == ["FAKEA", "FAKEB"]
    assert missing_symbols("gave up after 4 attempts; waiting for bars: FAKEB") == ["FAKEB"]
    assert missing_symbols("gave up after 4 attempts; bars missing") == []
    assert missing_symbols(None) == []


def test_typed_fills_and_orders_keep_every_stored_field(still_paper: StillPaper) -> None:
    assert set(FillView.model_fields) == {f.name for f in dataclasses.fields(Fill)}
    assert set(OrderView.model_fields) == set(IntentState.model_fields)

    still_paper.ingest()
    account = _account(still_paper)
    still_paper.services.paper_sessions.run_until(account.id)
    entries = still_paper.services.paper.entries_between(account.id, FIRST, LAST)
    assert any(e.fills for e in entries) and any(e.orders for e in entries)
    for entry in entries:
        detail = still_paper.client.get(f"{API}/sessions/{entry.session_date}").json()
        shown = detail["accounts"][0]["entry"]
        assert shown["fills"] == entry.fills and shown["orders"] == entry.orders
