"""Paper accounts through the API: promote, backfill, rename, archive, equity, ledger."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from _support.api import API
from _support.paper_api import CONFIG, FIRST, LAST, promote, promote_and_run


def test_promote_with_past_inception_queues_a_backfill(paper_client: TestClient) -> None:
    created = promote_and_run(paper_client)
    account = created["account"]
    assert account["calendar"] == "XNYS" and account["state"] == "active"
    assert account["initial_capital"] == 50_000
    assumptions = account["assumptions"]
    assert assumptions["engine"] == "reference"
    assert assumptions["price_basis"] == "raw_with_actions"
    assert assumptions["fill_timing"] and assumptions["commission"]
    assert "trial_count" in assumptions

    got = paper_client.get(f"{API}/paper-accounts/{account['id']}").json()
    assert got["sessions"] == 10 and got["last_session"] == LAST.isoformat()
    assert [a["id"] for a in paper_client.get(f"{API}/paper-accounts").json()] == [account["id"]]


def test_future_or_today_inception_needs_no_job(paper_client: TestClient) -> None:
    created = promote(paper_client, inception_date=LAST.isoformat())
    assert created["job_id"] is None and created["account"]["sessions"] == 0


def test_promote_a_stored_run_requires_raw_basis(paper_client: TestClient) -> None:
    body = {**CONFIG, "price_basis": "adjusted"}
    r = paper_client.post(f"{API}/runs", json=body)
    assert r.status_code == 202
    from _support.api import wait_for_job

    run_id = wait_for_job(paper_client, r.json()["job_id"])["result"]["run_id"]
    bad = paper_client.post(
        f"{API}/paper-accounts",
        json={"name": "x", "inception_date": FIRST.isoformat(), "run_id": run_id},
    )
    assert bad.status_code == 422
    assert bad.headers["content-type"].startswith("application/problem+json")
    assert "raw_with_actions" in bad.json()["errors"][0]["msg"]


@pytest.mark.parametrize(
    "extra",
    [
        {"config": None},  # neither run_id nor config
        {"run_id": "nope"},  # both
        {"config": None, "run_id": "nope"},  # unknown run
        {"config": {**CONFIG, "symbols": ["FAKEA", "MC.PA"]}},  # two calendars
        {"config": {**CONFIG, "price_basis": "adjusted"}},
    ],
)
def test_invalid_promotions_are_422_problems(
    paper_client: TestClient, extra: dict[str, object]
) -> None:
    body = {"name": "x", "inception_date": FIRST.isoformat(), "config": CONFIG, **extra}
    r = paper_client.post(f"{API}/paper-accounts", json=body)
    assert r.status_code == 422, r.text
    assert r.headers["content-type"].startswith("application/problem+json")
    assert paper_client.get(f"{API}/paper-accounts").json() == []


def test_rename_archive_and_unknown(paper_client: TestClient) -> None:
    account = promote_and_run(paper_client)["account"]
    url = f"{API}/paper-accounts/{account['id']}"
    patched = paper_client.patch(url, json={"name": "Renamed", "colour": "#112233"}).json()
    assert patched["name"] == "Renamed" and patched["colour"] == "#112233"
    assert patched["config_hash"] == account["config_hash"]
    assert paper_client.patch(url, json={"colour": "red"}).status_code == 422

    archived = paper_client.delete(url).json()
    assert archived["state"] == "archived" and archived["archived_at"]
    assert paper_client.get(f"{API}/paper-accounts").json() == []
    assert len(paper_client.get(f"{API}/paper-accounts?include_archived=true").json()) == 1
    # The journal survives archiving.
    assert len(paper_client.get(f"{url}/equity").json()["points"]) == 10
    missing = paper_client.get(f"{API}/paper-accounts/pa-nope")
    assert missing.status_code == 404
    assert missing.headers["content-type"].startswith("application/problem+json")


def test_equity_marks_backfilled_and_live_segments(paper_client: TestClient) -> None:
    account = promote_and_run(paper_client)["account"]
    body = paper_client.get(f"{API}/paper-accounts/{account['id']}/equity").json()
    points = body["points"]
    assert len(points) == 10 and points[0]["session"] == FIRST.isoformat()
    assert points[0]["backfilled"] and not points[-1]["backfilled"]
    kinds = [s["kind"] for s in body["segments"]]
    assert kinds == ["backfill", "live"]
    assert sum(s["sessions"] for s in body["segments"]) == 10
    assert body["assumptions"]["price_basis"] == "raw_with_actions"


def test_ledger_is_paged_double_entry(paper_client: TestClient) -> None:
    account = promote_and_run(paper_client)["account"]
    url = f"{API}/paper-accounts/{account['id']}/ledger"
    full = paper_client.get(f"{url}?limit=1000").json()
    assert full["total"] == len(full["entries"]) > 3
    for entry in full["entries"]:
        assert sum(p["debit"] for p in entry["postings"]) == pytest.approx(
            sum(p["credit"] for p in entry["postings"])
        )
    page = paper_client.get(f"{url}?limit=2&offset=1").json()
    assert page["total"] == full["total"]
    assert page["entries"] == full["entries"][1:3]
