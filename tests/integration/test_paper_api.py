"""Paper accounts through the API: promote, backfill, rename, archive, equity, ledger."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from _support.api import API, wait_for_job
from _support.paper_api import CONFIG, FIRST, LAST, promote, promote_and_run
from shadowdesk.core.config import RunConfig
from shadowdesk.paper.store import InvalidPaperAccountError, validate_paper_config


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


def _adjusted_run(client: TestClient) -> str:
    r = client.post(f"{API}/runs", json={**CONFIG, "price_basis": "adjusted"})
    assert r.status_code == 202
    run_id: str = wait_for_job(client, r.json()["job_id"])["result"]["run_id"]
    return run_id


def test_promote_a_stored_run_requires_raw_basis(paper_client: TestClient) -> None:
    run_id = _adjusted_run(paper_client)
    bad = paper_client.post(
        f"{API}/paper-accounts",
        json={"name": "x", "inception_date": FIRST.isoformat(), "run_id": run_id},
    )
    assert bad.status_code == 422
    assert bad.headers["content-type"].startswith("application/problem+json")
    assert "raw_with_actions" in bad.json()["errors"][0]["msg"]


def test_adjusted_run_is_promoted_on_the_raw_basis_when_asked(
    paper_client: TestClient,
) -> None:
    run_id = _adjusted_run(paper_client)
    account = promote(
        paper_client,
        config=None,
        run_id=run_id,
        price_basis="raw_with_actions",
        inception_date=LAST.isoformat(),
    )["account"]
    assert account["source_run_id"] == run_id
    assert account["config"]["price_basis"] == "raw_with_actions"
    assert account["assumptions"]["price_basis"] == "raw_with_actions"
    # The stored run itself is untouched.
    run = paper_client.get(f"{API}/runs/{run_id}").json()
    assert run["config"]["price_basis"] == "adjusted"


def test_a_backtrader_run_is_promoted_to_a_reference_account(paper_client: TestClient) -> None:
    body = {**CONFIG, "price_basis": "adjusted", "engine": "backtrader"}
    r = paper_client.post(f"{API}/runs", json=body)
    assert r.status_code == 202, r.text
    run_id = wait_for_job(paper_client, r.json()["job_id"])["result"]["run_id"]
    account = promote(
        paper_client,
        config=None,
        run_id=run_id,
        price_basis="raw_with_actions",
        inception_date=LAST.isoformat(),
    )["account"]
    assert account["config"]["engine"] == account["assumptions"]["engine"] == "reference"
    assert paper_client.get(f"{API}/runs/{run_id}").json()["config"]["engine"] == "backtrader"


def test_a_config_naming_another_engine_is_a_422(paper_client: TestClient) -> None:
    body = {
        "name": "x",
        "inception_date": FIRST.isoformat(),
        "config": {**CONFIG, "engine": "backtrader"},
    }
    r = paper_client.post(f"{API}/paper-accounts", json=body)
    assert r.status_code == 422, r.text
    assert r.json()["errors"][0]["loc"] == ["body", "engine"]
    assert paper_client.get(f"{API}/paper-accounts").json() == []


def test_the_paper_store_refuses_another_engine() -> None:
    config = RunConfig.model_validate({**CONFIG, "engine": "nautilus"})
    with pytest.raises(InvalidPaperAccountError, match="reference engine"):
        validate_paper_config(config, "XNYS")


def test_basis_override_with_a_config_is_a_422(paper_client: TestClient) -> None:
    body = {
        "name": "x",
        "inception_date": FIRST.isoformat(),
        "config": CONFIG,
        "price_basis": "raw_with_actions",
    }
    r = paper_client.post(f"{API}/paper-accounts", json=body)
    assert r.status_code == 422, r.text
    assert r.json()["errors"][0]["loc"] == ["body", "price_basis"]
    assert paper_client.get(f"{API}/paper-accounts").json() == []


def test_universe_config_is_stored_with_the_latest_version(paper_client: TestClient) -> None:
    for symbols in (["FAKEA"], ["FAKEA", "FAKEB"]):
        spec = {"name": "fake_pinned", "kind": "etf", "symbols": symbols}
        assert paper_client.post(f"{API}/universes", json=spec).status_code == 201
    config = {**CONFIG, "symbols": None, "universe": "fake_pinned", "universe_version": None}
    account = promote(paper_client, config=config, inception_date=LAST.isoformat())["account"]
    assert account["config"]["universe_version"] == 2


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
    blank = paper_client.patch(url, json={"name": "   "})
    assert blank.status_code == 422, blank.text
    assert blank.headers["content-type"].startswith("application/problem+json")
    assert blank.json()["errors"][0]["loc"] == ["body", "name"]
    assert paper_client.get(url).json()["name"] == "Renamed"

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
