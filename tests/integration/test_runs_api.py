"""Backtests end to end: ingest synthetic data, run through the API, read the stored result."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import polars as pl
import pytest
from fastapi.testclient import TestClient

from _support.api import wait_for_job
from _support.market import Clock, FakeProvider, make_actions, make_bars, utc
from shadowdesk.api.main import create_app
from shadowdesk.engines import parity, registry
from shadowdesk.engines.registry import is_installed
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
    app = create_app(
        web_dist=None,
        providers=lambda: [provider],
        clock=Clock(utc(2024, 3, 29, 22)),
        worker="embedded",
    )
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
    listed = {r["run_id"]: r for r in client.get(f"{API}/runs").json()["items"]}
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
        ({"strategy": "dual_momentum"}, ["body", "params"]),  # SPY, EFA, SHY, IEF missing
        (
            {"strategy": "ts_momentum", "params": {"long_short": True}},
            ["body", "execution.allow_short"],
        ),
        ({"execution": {"gross_cap": 1.5}}, ["body"]),  # leverage needs vol_target
        ({"overlays": [{"id": "nope"}]}, ["body", "overlays.0.id"]),
        ({"overlays": [{"id": "stops", "params": {"atr_mult": 0}}]}, ["body", "overlays.0.params"]),
        ({"overlays": [{"id": "vol_target"}, {"id": "stops"}]}, ["body", "overlays"]),
        ({"sleeves": [{"strategy": "sma_cross", "symbols": ["FAKEA"]}]}, ["body"]),
        (
            {
                "strategy": "stack",
                "symbols": None,
                "sleeves": [{"strategy": "nope", "symbols": ["FAKEA"]}],
            },
            ["body", "sleeves.0.strategy"],
        ),
        (
            {
                "strategy": "stack",
                "symbols": None,
                "sleeves": [{"strategy": "sma_cross", "symbols": ["FAKEZ"]}],
            },
            ["body", "symbols"],
        ),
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
    assert client.get(f"{API}/runs").json() == {"total": 0, "items": []}


def test_series_and_table_endpoints(client: TestClient) -> None:
    run_id = start_run(client)
    run = client.get(f"{API}/runs/{run_id}").json()

    equity = client.get(f"{API}/runs/{run_id}/equity").json()
    n = run["sessions"]
    assert len(equity["sessions"]) == len(equity["equity"]) == len(equity["cash"]) == n
    assert equity["equity"][-1] == run["final_equity"]
    assert equity["benchmark_equity"][-1] == run["benchmark"]["final_equity"]

    dd = client.get(f"{API}/runs/{run_id}/drawdown").json()
    assert len(dd["drawdown"]) == n and max(dd["drawdown"]) == 0.0
    assert min(dd["drawdown"]) == pytest.approx(run["metrics"]["max_drawdown"])
    assert min(v for v in dd["benchmark_drawdown"] if v is not None) == pytest.approx(
        run["benchmark"]["metrics"]["max_drawdown"]
    )

    trades = client.get(f"{API}/runs/{run_id}/trades").json()
    assert len(trades) == run["metrics"]["trades"] and all(t["reason"] for t in trades)
    assert all(t["decided_on"] < t["session"] for t in trades)  # next-open fills
    only_a = client.get(f"{API}/runs/{run_id}/trades", params={"symbol": "fakea"}).json()
    assert only_a and {t["symbol"] for t in only_a} == {"FAKEA"}

    last = client.get(f"{API}/runs/{run_id}/positions").json()
    assert last["session"] == run["last_session"] and len(last["sessions"]) == n
    held = sum(p["value"] for p in last["positions"])
    assert held + equity["cash"][-1] == pytest.approx(run["final_equity"], abs=0.01)
    early = client.get(f"{API}/runs/{run_id}/positions", params={"on": "2016-01-09"}).json()
    assert early["session"] == "2016-01-08"  # a Saturday maps to the session before
    too_early = client.get(f"{API}/runs/{run_id}/positions", params={"on": "2000-01-01"})
    assert too_early.status_code == 404

    page = client.get(f"{API}/runs/{run_id}/ledger", params={"limit": 5, "offset": 2}).json()
    assert page["total"] == run["ledger_entries"] and len(page["entries"]) == 5
    assert page["entries"][0]["entry_id"] < page["entries"][-1]["entry_id"]
    for entry in page["entries"]:
        debits = sum(p["debit"] for p in entry["postings"])
        assert debits == pytest.approx(sum(p["credit"] for p in entry["postings"]))

    for path in ("equity", "drawdown", "trades", "positions", "ledger"):
        assert client.get(f"{API}/runs/r-20240101-000000-abcdef/{path}").status_code == 404


def test_listing_filters_pages_and_rebuilds_the_index(client: TestClient) -> None:
    sma = start_run(client)
    hold = start_run(client, strategy="buy_and_hold")
    page = client.get(f"{API}/runs", params={"limit": 1}).json()
    assert page["total"] == 2 and [r["run_id"] for r in page["items"]] == [hold]
    second = client.get(f"{API}/runs", params={"limit": 1, "offset": 1}).json()
    assert [r["run_id"] for r in second["items"]] == [sma]
    only = client.get(f"{API}/runs", params={"strategy": "sma_cross"}).json()
    assert [r["run_id"] for r in only["items"]] == [sma]
    family = client.get(f"{API}/runs/{sma}").json()["assumptions"]["research_family"]
    assert client.get(f"{API}/runs", params={"family": family}).json()["total"] == 1

    # Runs stored before the index existed are indexed at startup, once.
    store = client.app.state.run_service.store  # type: ignore[attr-defined]
    with store.db.write() as conn:
        conn.exec_driver_sql("DELETE FROM runs")
    assert client.get(f"{API}/runs").json()["total"] == 0
    assert store.sync_index() == 2 and store.sync_index() == 0
    assert client.get(f"{API}/runs").json()["total"] == 2


def test_analytics_endpoint(client: TestClient) -> None:
    run_id = start_run(client)
    run = client.get(f"{API}/runs/{run_id}").json()
    assert run["data_changed"] is False
    a = client.get(f"{API}/runs/{run_id}/analytics").json()
    n = run["sessions"]
    assert len(a["sessions"]) == len(a["rolling_sharpe"]) == len(a["cumulative_costs"]) == n
    assert a["rolling_window"] == 252
    assert a["rolling_sharpe"][250] is None and a["rolling_sharpe"][-1] is not None
    total = 1.0
    for p in a["yearly"]:
        total *= 1 + p["value"]
    assert total - 1 == pytest.approx(run["metrics"]["total_return"])
    assert (a["monthly"][0]["year"], a["monthly"][0]["month"]) == (2016, 1)
    paid = run["costs"]["commissions"] + run["costs"]["slippage"]
    assert a["cumulative_costs"][-1] == pytest.approx(paid, abs=0.02)
    assert a["cost_annual_bps"] > 0
    assert client.get(f"{API}/runs/r-20240101-000000-abcdef/analytics").status_code == 404


def test_symbol_chart_endpoint(client: TestClient) -> None:
    run_id = start_run(client)
    run = client.get(f"{API}/runs/{run_id}").json()
    chart = client.get(f"{API}/runs/{run_id}/symbols/fakea").json()
    assert chart["symbol"] == "FAKEA" and chart["price_basis"] == "adjusted"
    assert chart["candles"][0]["session"] == run["first_session"]
    assert chart["candles"][-1]["session"] == run["last_session"]
    names = {i["name"]: i for i in chart["indicators"]}
    assert set(names) == {"sma_fast", "sma_slow"}
    assert names["sma_fast"]["pane"] == "price"
    assert len(names["sma_slow"]["values"]) == len(chart["candles"])
    assert len(chart["weights"]) == len(chart["candles"])
    assert chart["trades"] and all(t["reason"] for t in chart["trades"])
    assert chart["data_changed"] is False
    assert client.get(f"{API}/runs/{run_id}/symbols/FAKEC").status_code == 404
    assert client.get(f"{API}/runs/{run_id}/symbols/bad$").status_code == 422


def test_compare_endpoint(client: TestClient) -> None:
    sma = start_run(client)
    hold = start_run(client, strategy="buy_and_hold", price_basis="raw_with_actions")
    r = client.post(f"{API}/runs/compare", json={"run_ids": [sma, hold]})
    assert r.status_code == 200, r.text
    c = r.json()
    assert [x["run_id"] for x in c["runs"]] == [sma, hold]
    assert c["equity"][0][0] == c["equity"][1][0] == 1.0
    assert len(c["equity"][0]) == len(c["sessions"]) == len(c["drawdown"][1])
    assert c["correlation"][0][0] == 1.0
    assert c["correlation"][0][1] == pytest.approx(c["correlation"][1][0])
    assert -1 <= c["correlation"][0][1] <= 1
    rows = {m["key"]: m for m in c["metrics"]}
    assert rows["sharpe"]["direction"] == "higher" and len(rows["sharpe"]["values"]) == 2
    assert rows["volatility"]["direction"] == "lower"
    assert any(d.startswith("price basis differs") for d in c["differences"])

    for body in ({"run_ids": [sma]}, {"run_ids": [sma, sma]}, {"run_ids": [sma] * 7}):
        assert client.post(f"{API}/runs/compare", json=body).status_code == 422
    missing = {"run_ids": [sma, "r-20240101-000000-abcdef"]}
    assert client.post(f"{API}/runs/compare", json=missing).status_code == 404


def test_compare_without_overlap(client: TestClient) -> None:
    early = start_run(client, start="2016-01-04", end="2017-12-29", strategy="buy_and_hold")
    late = start_run(client, start="2019-01-02", end="2020-12-31", strategy="buy_and_hold")
    r = client.post(f"{API}/runs/compare", json={"run_ids": [early, late]})
    assert r.status_code == 422
    assert "fewer than two sessions" in r.json()["errors"][0]["msg"]


def test_defaults_trials_overlays_and_sort(client: TestClient) -> None:
    d = client.get(f"{API}/runs/defaults").json()
    assert d["execution"]["commission_bps"] == 5.0
    assert d["execution_schema"]["properties"]["commission_bps"]["title"] == "Commission (bps)"
    assert d["initial_capital"] == 100_000 and d["benchmark"] == "SPY"
    assert [(e["name"], e["label"], e["available"]) for e in d["engines"]] == [
        ("reference", "Reference", True),
        ("backtrader", "Backtrader", True),
        ("nautilus", "NautilusTrader", is_installed("nautilus")),
    ]
    limits = ["Adjusted prices only", "Whole shares only"]
    assert [e["limits"] for e in d["engines"]] == [[], limits, limits]
    overlays = client.get(f"{API}/overlays").json()
    assert [o["stage"] for o in overlays] == ["sleeve"] * 2 + ["combine"] + ["portfolio"] * 3
    vt = next(o for o in overlays if o["id"] == "vol_target")
    assert vt["default_params"]["target_vol"] == 0.10 and vt["references"]
    assert "max_leverage" in vt["params_schema"]["properties"]
    presets = client.get(f"{API}/presets").json()
    desk = presets[0]
    assert desk["id"] == "desk_stack" and desk["strategy"] == "stack"
    assert [s["strategy"] for s in desk["sleeves"]] == [
        "ts_momentum",
        "xs_momentum",
        "rsi2_mr",
        "zscore_mr",
    ]
    assert [o["id"] for o in desk["overlays"]] == [
        "regime_gate",
        "ensemble",
        "vol_target",
        "position_caps",
    ]
    family = "buy_and_hold:custom-x"
    assert client.get(f"{API}/trials/{family}").json() == {
        "family": family,
        "trial_count": 0,
        "next_trial": 1,
        "sharpe_std": None,
        "expected_max_sharpe": None,
    }
    hold = start_run(client, strategy="buy_and_hold")
    sma = start_run(client)
    fam = client.get(f"{API}/runs/{hold}").json()["assumptions"]["research_family"]
    assert client.get(f"{API}/trials/{fam}").json()["next_trial"] == 2

    by_sharpe = client.get(f"{API}/runs", params={"sort": "sharpe"}).json()["items"]
    sharpes = [r["sharpe"] for r in by_sharpe]
    assert sharpes == sorted(sharpes, reverse=True)
    assert {r["run_id"] for r in by_sharpe} == {hold, sma}
    assert client.get(f"{API}/runs", params={"sort": "nope"}).status_code == 422


def test_the_api_serves_the_measured_parity(client: TestClient) -> None:
    engines = ["reference", "backtrader", "nautilus"]
    strategies = client.get(f"{API}/strategies").json()
    for s in strategies:
        assert [p["engine"] for p in s["parity"]] == engines
        assert "pending" not in [p["status"] for p in s["parity"]], s["id"]

    keys = {s["id"] for s in strategies} | {"stack"}
    options = client.get(f"{API}/runs/defaults").json()["engines"]
    for option in options:
        assert set(option["parity"]) == keys
        assert "pending" not in [p["status"] for p in option["parity"].values()]
    # The Lab and the strategy page read the same measurement.
    sma = next(s for s in strategies if s["id"] == "sma_cross")
    assert [o["parity"]["sma_cross"] for o in options] == sma["parity"]
    measured = parity.parity_for("backtrader", "sma_cross")
    assert measured.trades > 0 and measured.datasets > 0
    assert sma["parity"][1] == {
        "engine": "backtrader",
        "status": measured.status,
        "note": measured.note,
        "trades": measured.trades,
        "datasets": measured.datasets,
    }


def test_parity_without_a_measurement_is_pending(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    status_file = tmp_path / "parity_status.json"
    status_file.write_text('{"engine_versions": {}, "results": {}}', encoding="utf-8")
    monkeypatch.setattr(parity, "STATUS_PATH", status_file)
    sma = client.get(f"{API}/strategies/sma_cross").json()["parity"]
    assert [p["status"] for p in sma] == ["exact", "pending", "pending"]
    options = client.get(f"{API}/runs/defaults").json()["engines"]
    assert [o["parity"]["stack"]["status"] for o in options] == ["exact", "pending", "pending"]


def test_symbol_chart_rescales_indicators_across_a_split(client: TestClient) -> None:
    run_id = start_run(client, params={"fast": 2, "slow": 3})
    chart = client.get(f"{API}/runs/{run_id}/symbols/FAKEA").json()
    fast = next(i for i in chart["indicators"] if i["name"] == "sma_fast")
    # Before the 2020 split the strategy saw 4x higher prices; on the chart's
    # end-adjusted scale the short average must stay close to the candle close.
    for candle, value in zip(chart["candles"], fast["values"], strict=True):
        if value is not None and candle["session"] < "2020-08-31":
            assert value == pytest.approx(candle["close"], rel=0.1)


def test_a_stack_run_end_to_end(client: TestClient) -> None:
    sleeves = [
        {"strategy": "sma_cross", "symbols": ["FAKEA", "FAKEB"], "params": {"fast": 10}},
        {"strategy": "risk_parity", "symbols": ["FAKEA", "FAKEB"]},
        {"strategy": "sma_cross", "symbols": ["FAKEB"]},
    ]
    overlays = [
        {"id": "regime_gate"},
        {"id": "ensemble", "params": {"method": "equal_risk"}},
        {"id": "vol_target", "params": {"target_vol": 0.08}},
        {"id": "position_caps", "params": {"max_weight": 0.6}},
    ]
    run_id = start_run(client, strategy="stack", symbols=None, sleeves=sleeves, overlays=overlays)
    run = client.get(f"{API}/runs/{run_id}").json()
    config = run["config"]
    assert [s["strategy"] for s in config["sleeves"]] == ["sma_cross", "risk_parity", "sma_cross"]
    assert config["sleeves"][0]["params"] == {"fast": 10, "slow": 200}
    assert config["overlays"][3]["params"]["asset_classes"]["SPY"] == "equity"
    assert config["execution"]["gross_cap"] == 2.0  # raised to vol_target's max_leverage
    a = run["assumptions"]
    assert a["research_family"] == "stack:risk_parity+sma_cross"
    assert a["margin"].startswith("up to 100% of equity borrowed")
    assert run["symbols"] == ["FAKEA", "FAKEB"]
    assert "margin_interest" in run["costs"]

    stack = client.get(f"{API}/runs/{run_id}/stack").json()
    assert len(stack["sessions"]) > 100
    assert {"stack.gross", "sleeve.sma_cross.raw_gross", "sleeve.sma_cross#2.raw_gross"} <= set(
        stack["series"]
    )
    assert all(len(v) == len(stack["sessions"]) for v in stack["series"].values())

    trades = client.get(f"{API}/runs/{run_id}/trades").json()
    assert trades and "ensemble equal_risk" in trades[0]["reason"]

    single = start_run(client, overlays=[{"id": "position_caps", "params": {"max_weight": 0.3}}])
    single_run = client.get(f"{API}/runs/{single}").json()
    assert single_run["assumptions"]["research_family"].startswith("sma_cross:custom-")
    assert client.get(f"{API}/runs/{single}/stack").json()["series"]["stack.gross"]
    plain = start_run(client)
    assert client.get(f"{API}/runs/{plain}/stack").json() == {"sessions": [], "series": {}}

    used = client.get(f"{API}/runs", params={"uses": "risk_parity"}).json()
    assert used["total"] == 1 and used["items"][0]["sleeves"][1] == "risk_parity"
    assert client.get(f"{API}/runs", params={"uses": "sma_cross"}).json()["total"] == 3
    summary = used["items"][0]
    assert summary["overlays"] == ["regime_gate", "ensemble", "vol_target", "position_caps"]


NAUTILUS = pytest.param(
    "nautilus",
    marks=pytest.mark.skipif(not is_installed("nautilus"), reason="optional extra not installed"),
)


@pytest.mark.parametrize("engine", ["backtrader", NAUTILUS])
def test_a_run_on_another_engine_matches_the_reference(client: TestClient, engine: str) -> None:
    reference = start_run(client)
    other = start_run(client, engine=engine)
    a = client.get(f"{API}/runs/{reference}").json()
    b = client.get(f"{API}/runs/{other}").json()
    assert b["config"]["engine"] == b["assumptions"]["engine"] == engine
    assert b["final_equity"] == pytest.approx(a["final_equity"], rel=0.001)
    assert b["benchmark"] == a["benchmark"]  # always on the reference engine
    assert b["config_hash"] != a["config_hash"]
    listed = {r["run_id"]: r for r in client.get(f"{API}/runs").json()["items"]}
    assert (listed[reference]["engine"], listed[other]["engine"]) == ("reference", engine)
    compared = client.post(f"{API}/runs/compare", json={"run_ids": [reference, other]}).json()
    assert f"engine differs: reference vs {engine}" in compared["differences"]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"price_basis": "raw_with_actions"}, "adjusted prices only"),
        ({"execution": {"fractional_shares": True}}, "whole shares only"),
    ],
)
@pytest.mark.parametrize("engine", ["backtrader", NAUTILUS])
def test_settings_an_engine_cannot_run_are_refused(
    client: TestClient, engine: str, body: dict[str, Any], message: str
) -> None:
    payload = {"strategy": "sma_cross", "symbols": ["FAKEA"], "engine": engine} | PERIOD | body
    r = client.post(f"{API}/runs", json=payload)
    assert r.status_code == 422, r.text
    assert r.json()["errors"][0]["loc"] == ["body", "engine"]
    assert message in r.json()["errors"][0]["msg"]


def test_a_missing_engine_is_listed_and_refused(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    find_spec = registry.find_spec
    monkeypatch.setattr(
        registry,
        "find_spec",
        lambda name: None if name == "nautilus_trader" else find_spec(name),
    )
    engines = client.get(f"{API}/runs/defaults").json()["engines"]
    nautilus = next(e for e in engines if e["name"] == "nautilus")
    assert not nautilus["available"] and nautilus["note"] == "Not installed: run just setup"
    stack = {"strategy": "stack", "sleeves": [{"strategy": "sma_cross", "symbols": ["FAKEA"]}]}
    for body in ({"strategy": "sma_cross", "symbols": ["FAKEA"]}, stack):
        r = client.post(f"{API}/runs", json=body | PERIOD | {"engine": "nautilus"})
        assert r.status_code == 422, r.text
        error = r.json()["errors"][0]
        assert error["loc"] == ["body", "engine"]
        assert error["msg"] == "NautilusTrader is not installed: run just setup"
