"""Backtests end to end: ingest synthetic data, run through the API, read the stored result."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator
from typing import Any

import polars as pl
import pytest
from fastapi.testclient import TestClient

from _support.api import wait_for_job
from _support.market import Clock, FakeProvider, make_actions, make_bars, utc
from shadowdesk.api.main import create_app
from shadowdesk.settings import get_settings

D = dt.date
API = "/api/v1"
PERIOD = {"start": "2016-01-04", "end": "2023-12-29"}
PRICES = ("open", "high", "low", "close")


@pytest.fixture
def client() -> Iterator[TestClient]:
    broken = make_bars(D(2012, 1, 3), D(2024, 3, 28), base=30).with_columns(
        pl.when(pl.col("session_date") == D(2019, 5, 2))
        .then(0.0)
        .otherwise(pl.col("low"))
        .alias("low")
    )
    split_on = D(2020, 8, 31)
    after = pl.col("session_date") >= split_on
    fakea = make_bars(D(2010, 1, 4), D(2024, 3, 28), drift=0.0004).with_columns(
        *[pl.when(after).then(pl.col(c) / 4).otherwise(pl.col(c)).alias(c) for c in PRICES],
        pl.when(after).then(pl.col("volume") * 4).otherwise(pl.col("volume")).alias("volume"),
    )
    provider = FakeProvider(
        bars={
            "FAKEA": fakea,
            "FAKEB": make_bars(D(2012, 1, 3), D(2024, 3, 28), base=40, drift=-0.0002),
            "FAKEC": broken,
        },
        actions={
            "FAKEA": make_actions([(D(2018, 6, 15), "dividend", 0.5), (split_on, "split", 4.0)])
        },
    )
    app = create_app(web_dist=None, providers=lambda: [provider], clock=Clock(utc(2024, 3, 29, 22)))
    with TestClient(app) as c:
        r = c.post(f"{API}/data/refresh", json={"symbols": ["FAKEA", "FAKEB", "FAKEC"]})
        assert wait_for_job(c, r.json()["job_id"])["state"] == "succeeded"
        yield c


def start_run(client: TestClient, **body: Any) -> str:
    payload = {"strategy": "sma_cross", "symbols": ["FAKEA", "FAKEB"], "benchmark": "FAKEB"}
    payload |= PERIOD | body
    r = client.post(f"{API}/runs", json=payload)
    assert r.status_code == 202, r.text
    job = wait_for_job(client, r.json()["job_id"])
    assert job["state"] == "succeeded", job
    return str(job["result"]["run_id"])


def test_run_returns_metrics_assumptions_and_tables(client: TestClient) -> None:
    run_id = start_run(client)
    run = client.get(f"{API}/runs/{run_id}").json()

    assert run["status"] == "completed" and run["symbols"] == ["FAKEA", "FAKEB"]
    a = run["assumptions"]
    assert a["engine"] == "reference" and a["price_basis"] == "adjusted"
    assert a["fill_timing"] == "next_open" and not a["frictionless"]
    assert a["commission"] == "max(1, 5 bps x notional)"
    assert a["risk_free"] == "none (0%)" and a["trial_count"] == 1
    assert a["research_family"].startswith("sma_cross:custom-")
    m = run["metrics"]
    for key in ("cagr", "sharpe", "max_drawdown", "psr", "turnover", "beta", "cost_drag"):
        assert m[key] is not None, key
    assert m["sessions"] == run["sessions"] > 1900
    assert run["warmup_sessions"] == 200 and run["first_session"] == "2016-01-04"
    assert run["costs"]["commissions"] > 0 and run["costs"]["dividends"] == 0
    assert run["benchmark"]["symbol"] == "FAKEB" and run["benchmark"]["metrics"]["trades"] == 1
    assert run["config"]["params"] == {"fast": 50, "slow": 200}  # resolved defaults
    assert len(run["config_hash"]) == len(run["data_snapshot_hash"]) == 64
    assert "sharpe" in run["metric_definitions"]

    runs_dir = get_settings().paths.results_dir / "runs" / run_id
    names = {p.name for p in runs_dir.iterdir()}
    assert {"run.json", "equity.parquet", "fills.parquet", "ledger.parquet"} <= names
    equity = pl.read_parquet(runs_dir / "equity.parquet")
    assert equity.height == run["sessions"] and equity["equity"][-1] == run["final_equity"]
    ledger = pl.read_parquet(runs_dir / "ledger.parquet")
    assert ledger["debit"].sum() == pytest.approx(ledger["credit"].sum())


def test_raw_basis_credits_dividends_and_reruns_are_identical(client: TestClient) -> None:
    first = client.get(f"{API}/runs/{start_run(client, price_basis='raw_with_actions')}").json()
    second = client.get(f"{API}/runs/{start_run(client, price_basis='raw_with_actions')}").json()
    assert first["costs"]["dividends"] > 0
    assert first["config_hash"] == second["config_hash"]
    assert first["data_snapshot_hash"] == second["data_snapshot_hash"]
    assert first["final_equity"] == second["final_equity"]
    assert first["metrics"] == second["metrics"]
    assert (first["assumptions"]["trial_count"], second["assumptions"]["trial_count"]) == (1, 2)
    listed = {r["run_id"]: r for r in client.get(f"{API}/runs").json()}
    assert {first["run_id"], second["run_id"]} <= set(listed)
    assert listed[second["run_id"]]["trial_count"] == 2
    assert listed[first["run_id"]]["price_basis"] == "raw_with_actions"


def test_universe_run_pins_the_version_and_warns_without_benchmark_data(client: TestClient) -> None:
    created = client.post(
        f"{API}/universes", json={"name": "synthetic_test", "kind": "etf", "symbols": ["FAKEA"]}
    )
    assert created.status_code == 201
    r = client.post(
        f"{API}/runs",
        json={"strategy": "buy_and_hold", "universe": "synthetic_test"} | PERIOD,
    )
    job = wait_for_job(client, r.json()["job_id"])
    run = client.get(f"{API}/runs/{job['result']['run_id']}").json()
    assert run["universe"] == {"name": "synthetic_test", "version": 1}
    assert run["config"]["universe_version"] == 1
    assert run["assumptions"]["research_family"] == "buy_and_hold:synthetic_test"
    assert run["benchmark"] is None
    assert any("Benchmark SPY has no stored data" in w for w in run["warnings"])
    assert run["metrics"]["trades"] == 1


def test_quality_errors_exclude_unless_acknowledged(client: TestClient) -> None:
    run = client.get(
        f"{API}/runs/{start_run(client, symbols=['FAKEA', 'FAKEC'], strategy='buy_and_hold')}"
    ).json()
    assert run["symbols"] == ["FAKEA"]
    assert run["excluded"][0]["symbol"] == "FAKEC"
    assert "non_positive_prices" in run["excluded"][0]["reason"]

    only_bad = client.post(
        f"{API}/runs", json={"strategy": "buy_and_hold", "symbols": ["FAKEC"]} | PERIOD
    )
    assert only_bad.status_code == 422
    assert only_bad.json()["errors"][0]["loc"] == ["body", "symbols"]

    acked = start_run(
        client,
        symbols=["FAKEC"],
        strategy="buy_and_hold",
        acknowledged_quality_errors=["fakec"],
    )
    run = client.get(f"{API}/runs/{acked}").json()
    assert run["symbols"] == ["FAKEC"]
    assert any("acknowledged" in w for w in run["warnings"])


@pytest.mark.parametrize(
    ("body", "loc"),
    [
        ({"strategy": "nope"}, ["body", "strategy"]),
        ({"params": {"fast": 300}}, ["body", "params"]),
        ({"end": "2015-01-01"}, ["body"]),
        ({"universe": "core_etf_us"}, ["body"]),
        ({"symbols": None, "universe": "missing_universe"}, ["body", "universe"]),
        ({"execution": {"gross_cap": 3}}, ["body", "execution", "gross_cap"]),
        ({"execution": {"leverage": 3}}, ["body", "execution", "leverage"]),
        ({"symbols": ["FAKEZ"]}, ["body", "symbols"]),
        ({"symbols": ["FAKEA", "MC.PA"]}, ["body", "symbols"]),
    ],
)
def test_invalid_requests_are_field_errors(
    client: TestClient, body: dict[str, Any], loc: list[str]
) -> None:
    payload = {"strategy": "sma_cross", "symbols": ["FAKEA"]} | PERIOD | body
    r = client.post(f"{API}/runs", json=payload)
    assert r.status_code == 422, r.text
    assert r.headers["content-type"].startswith("application/problem+json")
    assert r.json()["errors"][0]["loc"][: len(loc)] == loc


def test_execution_overrides_and_frictionless_label(client: TestClient) -> None:
    run_id = start_run(
        client,
        execution={"commission_bps": 0, "commission_min": 0, "half_spread_bps": 0},
        strategy="buy_and_hold",
    )
    run = client.get(f"{API}/runs/{run_id}").json()
    assert run["assumptions"]["frictionless"] is True
    assert run["costs"]["commissions"] == 0 and run["costs"]["slippage"] == 0
    assert run["config"]["execution"]["rebalance_band"] == 0.02  # default kept


def test_strategies_endpoints(client: TestClient) -> None:
    items = client.get(f"{API}/strategies").json()
    by_id = {s["id"]: s for s in items}
    assert {"sma_cross", "buy_and_hold"} <= set(by_id)
    sma = client.get(f"{API}/strategies/sma_cross").json()
    assert sma["default_params"] == {"fast": 50, "slow": 200}
    assert set(sma["params_schema"]["properties"]) == {"fast", "slow"}
    assert sma["references"][0]["year"] == 1992 and sma["family"] == "trend"
    assert client.get(f"{API}/strategies/nope").status_code == 404


def test_unknown_runs_are_404(client: TestClient) -> None:
    assert client.get(f"{API}/runs/r-20240101-000000-abcdef").status_code == 404
    assert client.get(f"{API}/runs/..%2Fsecrets").status_code == 404
    assert client.get(f"{API}/runs").json() == []
