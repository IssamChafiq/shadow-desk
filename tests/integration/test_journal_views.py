"""Typed journal entry and daily P&L: what the API serves against what is stored."""

from __future__ import annotations

import datetime as dt

import pytest
from fastapi.testclient import TestClient

from _support.api import API, wait_for_job
from _support.paper_api import LAST, promote_and_run
from shadowdesk.api.paper_views import entry_view
from shadowdesk.paper.models import JournalEntry
from shadowdesk.paper.store import PaperStore
from shadowdesk.services import Services


def _stored(client: TestClient, account_id: str) -> list[JournalEntry]:
    services: Services = client.app.state.services  # type: ignore[attr-defined]
    store: PaperStore = services.paper
    account = store.get_account(account_id)
    return store.entries_between(account_id, account.inception_date, dt.date.max)


def test_entry_is_typed_in_account_currency_and_reading_changes_nothing(
    paper_client: TestClient,
) -> None:
    account = promote_and_run(paper_client)["account"]
    before = _stored(paper_client, account["id"])
    # A day with holdings, and one with fills (costs).
    stored = next(e for e in reversed(before) if e.positions)
    day = paper_client.get(f"{API}/sessions/{stored.session_date}").json()["accounts"][0]
    view = day["entry"]

    assert view["equity"]["equity"] == stored.equity["equity_cents"] / 100
    assert view["equity"]["cash"] == stored.equity["cash_cents"] / 100
    assert view["positions"][0]["value"] == stored.positions[0]["value_cents"] / 100
    assert view["metrics"]["equity_change"] == stored.metrics["equity_change_cents"] / 100
    assert view["metrics"]["commission"] == stored.metrics["commission"]
    assert "ledger_entries" not in view["metrics"]
    symbol = stored.positions[0]["symbol"]
    assert view["bars"][symbol] == stored.bars[symbol]
    assert view["content_hash"] == stored.content_hash
    assert _stored(paper_client, account["id"]) == before


def test_daily_pnl_is_the_change_in_equity(paper_client: TestClient) -> None:
    account = promote_and_run(paper_client)["account"]
    body = paper_client.get(f"{API}/paper-accounts/{account['id']}/equity").json()
    previous = body["initial_capital"]
    for point in body["points"]:
        assert point["daily_pnl"] == pytest.approx(point["equity"] - previous)
        assert point["daily_return"] == pytest.approx(point["equity"] / previous - 1)
        previous = point["equity"]
    assert len(body["points"]) == 10


def test_recomputed_session_serves_the_latest_revision(paper_client: TestClient) -> None:
    account = promote_and_run(paper_client)["account"]
    r = paper_client.post(
        f"{API}/sessions/recompute", json={"account_id": account["id"], "date": LAST.isoformat()}
    )
    assert wait_for_job(paper_client, r.json()["job_id"])["state"] == "succeeded"
    latest = _stored(paper_client, account["id"])[-1]
    point = paper_client.get(f"{API}/paper-accounts/{account['id']}/equity").json()["points"][-1]
    assert point["revision"] == latest.revision == 2
    assert point["daily_pnl"] == latest.metrics["equity_change_cents"] / 100
    assert point["daily_return"] == latest.metrics["daily_return"]


def test_entry_without_optional_metrics_loads_and_cents_convert(
    paper_client: TestClient,
) -> None:
    account = promote_and_run(paper_client)["account"]
    entry = _stored(paper_client, account["id"])[-1]
    old = entry.model_copy(
        update={"metrics": {"equity_change_cents": -1234, "daily_return": -0.01}}
    )
    metrics = entry_view(old).metrics
    assert metrics.equity_change == -12.34
    assert metrics.total_return is None and metrics.trades is None
    assert metrics.warnings == [] and metrics.skipped_orders == [] and metrics.actions == []

    full = entry.model_copy(
        update={
            "metrics": entry.metrics
            | {
                "skipped_orders": [
                    {
                        "intent": {
                            "decided_on": "2024-03-27",
                            "symbol": "FAKEA",
                            "side": "buy",
                            "target_weight": 0.5,
                            "current_weight": 0.0,
                            "reason": "signal",
                            "est_quantity": None,
                        },
                        "status": "skipped",
                        "filled_quantity": 0.0,
                        "session": "2024-03-28",
                        "note": "no cash left for this buy",
                    }
                ],
                "actions": [
                    {
                        "session": "2024-03-20",
                        "symbol": "FAKEA",
                        "kind": "dividend",
                        "value": 0.4,
                        "detail": "dividend",
                        "cash_cents": 250,
                    }
                ],
            }
        }
    )
    metrics = entry_view(full).metrics
    assert metrics.skipped_orders[0].note == "no cash left for this buy"
    assert metrics.actions[0].cash == 2.5
