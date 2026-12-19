"""Sessions, leaderboard and notifications through the API."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from _support.api import API, wait_for_job
from _support.paper_api import FIRST, LAST, promote_and_run


def test_run_today_is_idempotent(paper_client: TestClient) -> None:
    account = promote_and_run(paper_client)["account"]
    before = paper_client.get(f"{API}/sessions/{LAST}").json()["accounts"][0]["entry"][
        "content_hash"
    ]
    r = paper_client.post(f"{API}/sessions/run-today")
    assert r.status_code == 202
    assert wait_for_job(paper_client, r.json()["job_id"])["state"] == "succeeded"
    detail = paper_client.get(f"{API}/sessions/{LAST}").json()["accounts"][0]
    assert detail["entry"]["content_hash"] == before and detail["revisions"] == 1
    assert paper_client.get(f"{API}/paper-accounts/{account['id']}").json()["sessions"] == 10
    assert (
        paper_client.post(f"{API}/sessions/run-today", json={"accounts": ["pa-x"]}).status_code
        == 404
    )


def test_session_list_defaults_to_the_latest_day(paper_client: TestClient) -> None:
    assert paper_client.get(f"{API}/sessions").json() == {"date": None, "accounts": []}
    promote_and_run(paper_client)
    day = paper_client.get(f"{API}/sessions").json()
    assert day["date"] == LAST.isoformat()
    (row,) = day["accounts"]
    assert row["status"]["status"] == "done" and row["entry"]["equity"]["equity_cents"] > 0
    assert row["assumptions"]["engine"] == "reference"
    assert all(o["reason"] for o in row["entry"]["orders"])
    earlier = paper_client.get(f"{API}/sessions?date={FIRST}").json()["accounts"][0]
    assert earlier["entry"]["backfilled"] is True


def test_recompute_appends_a_revision_with_a_diff(paper_client: TestClient) -> None:
    account = promote_and_run(paper_client)["account"]
    r = paper_client.post(
        f"{API}/sessions/recompute", json={"account_id": account["id"], "date": LAST.isoformat()}
    )
    assert r.status_code == 202
    assert wait_for_job(paper_client, r.json()["job_id"])["state"] == "succeeded"
    detail = paper_client.get(f"{API}/sessions/{LAST}").json()["accounts"][0]
    assert detail["revisions"] == 2 and detail["entry"]["revision"] == 2
    assert detail["entry"]["kind"] == "recompute"
    assert [e["revision"] for e in detail["all_revisions"]] == [1, 2]
    (diff,) = detail["diffs"]
    assert (diff["from_revision"], diff["to_revision"]) == (1, 2)
    assert diff["changed"] == [] and detail["data_changes"] == []


def test_recompute_rejects_unknown_and_archived(paper_client: TestClient) -> None:
    account = promote_and_run(paper_client)["account"]
    url = f"{API}/sessions/recompute"
    assert (
        paper_client.post(url, json={"account_id": "pa-x", "date": "2024-03-28"}).status_code == 404
    )
    assert (
        paper_client.post(url, json={"account_id": account["id"], "date": "2024-01-02"}).status_code
        == 404
    )
    paper_client.delete(f"{API}/paper-accounts/{account['id']}")
    assert (
        paper_client.post(url, json={"account_id": account["id"], "date": "2024-03-28"}).status_code
        == 409
    )


def test_leaderboard_ranks_with_labels(paper_client: TestClient) -> None:
    promote_and_run(paper_client, name="A")
    promote_and_run(paper_client, name="B", initial_capital=10_000)
    for period in ("today", "mtd", "ytd", "itd"):
        body = paper_client.get(f"{API}/leaderboard?period={period}").json()
        assert body["period"] == period and len(body["rows"]) == 2
        returns = [r["return_pct"] for r in body["rows"]]
        assert returns == sorted(returns, reverse=True)
        assert body["rows"][0]["assumptions"]["price_basis"] == "raw_with_actions"
    itd = paper_client.get(f"{API}/leaderboard?period=itd").json()["rows"][0]
    assert itd["sessions"] == 10
    assert itd["end_equity"] - itd["start_equity"] == pytest.approx(itd["pnl"])
    assert paper_client.get(f"{API}/leaderboard?period=weekly").status_code == 422


def test_notifications_list_and_mark_read(paper_client: TestClient) -> None:
    promote_and_run(paper_client)
    listed = paper_client.get(f"{API}/notifications").json()
    assert listed["unread"] == len(listed["items"]) > 0
    first = listed["items"][0]
    done = paper_client.post(f"{API}/notifications/{first['id']}/read").json()
    assert done["read_at"]
    assert paper_client.get(f"{API}/notifications").json()["unread"] == listed["unread"] - 1
    assert len(paper_client.get(f"{API}/notifications?unread_only=true").json()["items"]) == (
        listed["unread"] - 1
    )
    assert paper_client.post(f"{API}/notifications/99999/read").status_code == 404
