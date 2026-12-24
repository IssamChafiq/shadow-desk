"""The vault through the real API, services and worker.

The vault period is February 2024, or all of 2024 to date for paper accounts.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from _support.api import API, wait_for_job
from _support.paper_api import CONFIG, FIRST, LAST, promote_and_run
from shadowdesk.data.calendars import previous_session
from shadowdesk.services import Services
from shadowdesk.settings import get_settings

FEBRUARY = ("2024-02-01", "2024-02-29")
AFTER = {"start": FIRST.isoformat(), "end": LAST.isoformat()}
"""Entirely after February."""
INTO = {"start": "2024-01-02", "end": "2024-02-01"}
"""Ends on the vault's first day."""


def _set_env(monkeypatch: pytest.MonkeyPatch, start: str, end: str) -> None:
    monkeypatch.setenv("SHADOWDESK_VAULT__START", start)
    monkeypatch.setenv("SHADOWDESK_VAULT__END", end)
    get_settings.cache_clear()


@pytest.fixture
def february(monkeypatch: pytest.MonkeyPatch) -> None:
    """Request it before ``paper_client``: the app reads its settings when built."""
    _set_env(monkeypatch, *FEBRUARY)


def _services(client: TestClient) -> Services:
    built: Services = client.app.state.services  # type: ignore[attr-defined]
    return built


def _post_run(client: TestClient, **over: Any) -> Any:
    return client.post(f"{API}/runs", json={**CONFIG, **over})


def _run(client: TestClient, **over: Any) -> str:
    accepted = _post_run(client, **over)
    assert accepted.status_code == 202, accepted.text
    job = wait_for_job(client, accepted.json()["job_id"])
    assert job["state"] == "succeeded", job
    return str(job["result"]["run_id"])


def _detail(client: TestClient, run_id: str) -> dict[str, Any]:
    body: dict[str, Any] = client.get(f"{API}/runs/{run_id}").json()
    return body


def _loc(response: Any) -> list[list[str]]:
    assert response.status_code == 422, response.text
    return [error["loc"] for error in response.json()["errors"]]


def test_blocked_then_unlocked_and_only_later_runs_are_tagged(
    february: None, paper_client: TestClient
) -> None:
    earlier = _run(paper_client, **AFTER)
    refused = _post_run(paper_client, **INTO)
    assert _loc(refused) == [["body", "end"]]
    assert "End the run by 2024-01-31" in refused.json()["errors"][0]["msg"]
    _run(paper_client, start=INTO["start"], end="2024-01-31")

    opened = paper_client.post(f"{API}/vault/unlock", json={"reason": "final test"})
    assert opened.status_code == 200, opened.text
    assert opened.json()["locked"] is False and len(opened.json()["unlocks"]) == 1
    again = paper_client.post(f"{API}/vault/unlock", json={"reason": "once more"})
    assert _loc(again) == [["body", "reason"]]

    later = _run(paper_client, **INTO)
    assert _detail(paper_client, later)["trials"]["post_vault"] is True
    assert _detail(paper_client, earlier)["trials"]["post_vault"] is False


def test_warm_up_may_read_the_vault(february: None, paper_client: TestClient) -> None:
    services = _services(paper_client)
    run_id = _run(paper_client, params={"fast": 3, "slow": 20}, start="2024-03-01")
    record = services.runs.store.load(run_id)
    warmup_start = previous_session("XNYS", record.first_session, record.warmup_sessions)
    assert record.warmup_sessions > 0 and warmup_start.isoformat() <= FEBRUARY[1]
    assert services.vault.state().locked


def test_paper_accounts_and_promotions_are_never_blocked(paper_client: TestClient) -> None:
    stored = _run(paper_client)  # made while the vault is far in the past
    grown = {"start": "1990-01-01", "end": LAST.isoformat()}
    assert paper_client.put(f"{API}/settings", json={"vault": grown}).status_code == 200
    assert _loc(_post_run(paper_client)) == [["body", "end"]]

    # A backfilled paper account, from a config and from a stored run, inside the vault.
    for over in ({}, {"config": None, "run_id": stored}):
        account = promote_and_run(paper_client, **over)["account"]
        ledger = paper_client.get(f"{API}/paper-accounts/{account['id']}").json()
        assert ledger["inception_date"] == FIRST.isoformat()
        sessions = _services(paper_client).paper.entries_between(account["id"], FIRST, LAST)
        assert sessions[-1].session_date == LAST
    assert paper_client.get(f"{API}/vault").json()["locked"] is True


def test_a_shrinking_period_is_refused_and_stores_nothing(
    february: None, paper_client: TestClient
) -> None:
    body = {
        "schedule": {"us_session_run_time": "22:45"},
        "vault": {"start": "2024-02-02", "end": FEBRUARY[1]},
    }
    assert _loc(paper_client.put(f"{API}/settings", json=body)) == [["body", "vault.start"]]
    stored = paper_client.get(f"{API}/settings").json()
    assert stored["vault"] == {"start": FEBRUARY[0], "end": FEBRUARY[1]}
    assert stored["schedule"]["us_session_run_time"] == "23:15"

    grown = {"start": "2024-01-02", "end": FEBRUARY[1]}
    assert paper_client.put(f"{API}/settings", json={"vault": grown}).status_code == 200
    assert paper_client.get(f"{API}/vault").json()["start"] == grown["start"]


def test_the_first_paper_account_sets_the_automatic_period(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    monkeypatch.delenv("SHADOWDESK_VAULT__START")
    monkeypatch.delenv("SHADOWDESK_VAULT__END")
    get_settings.cache_clear()
    client: TestClient = request.getfixturevalue("paper_client")
    today = client.get(f"{API}/vault").json()
    assert (today["start"], today["end"], today["source"]) == ("2023-03-28", "2024-03-27", "today")

    promote_and_run(client)
    state = client.get(f"{API}/vault").json()
    assert (state["start"], state["end"]) == ("2023-03-15", "2024-03-14")
    assert state["source"] == "first_paper_account" and state["locked"] is True
    assert _loc(_post_run(client)) == [["body", "end"]]
    _run(client, **AFTER)
